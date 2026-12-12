"""Split (invoice - tracked spend) into causes.

The identity that always holds:  invoice - tracked = sum(causes)
where "unexplained" is one of the causes and is computed as the remainder.

Each cause is marked "measured" (follows from the data) or "estimated" (needs an
assumption). Keep that distinction visible: it is the honest part of the report.
"""
from collections import defaultdict

from .models import TOKEN_TYPES, CallEvent, InvoiceRow, UsageRow
from .pricing import PriceBook, cost

CAUSES = {
    "untagged_keys": ("Keys that never log", "measured"),
    "timeouts": ("Billed calls that timed out", "estimated"),
    "missing_logs": ("Other unlogged calls", "estimated"),
    "duplicate_logs": ("Calls logged twice", "measured"),
    "cache_pricing": ("Tracker mispriced cached tokens", "measured"),
    "price_list": ("Tracker price list is wrong", "measured"),
    "non_token": ("Charges that are not tokens", "measured"),
    "credits": ("Credits and refunds", "measured"),
    "unexplained": ("Unexplained", "remainder"),
}
CACHE_TYPES = {"cache_read", "cache_write_5m", "cache_write_1h"}


def dedupe(events: list[CallEvent]) -> tuple[list[CallEvent], list[CallEvent]]:
    seen, unique, dupes = set(), [], []
    for e in events:
        key = (e.provider, e.request_id)
        (dupes if key in seen else unique).append(e)
        seen.add(key)
    return unique, dupes


def billed_rates(usage: list[UsageRow], invoice: list[InvoiceRow]) -> PriceBook:
    """Effective USD per million tokens, derived from what was actually charged."""
    money, tokens = defaultdict(float), defaultdict(int)
    for r in invoice:
        if r.token_type and r.amount_usd >= 0:  # credits are not a price change
            money[(r.provider, r.model, r.token_type)] += r.amount_usd
    for u in usage:
        tokens[(u.provider, u.model, u.token_type)] += u.tokens
    return {k: money[k] / tokens[k] * 1_000_000 for k in money if tokens.get(k)}


def reconcile(usage: list[UsageRow], invoice: list[InvoiceRow],
              events: list[CallEvent], tracker: PriceBook) -> dict:
    unique, dupes = dedupe(events)
    rates = billed_rates(usage, invoice)
    causes = dict.fromkeys(CAUSES, 0.0)

    invoice_total = sum(r.amount_usd for r in invoice)
    causes["credits"] = sum(r.amount_usd for r in invoice if r.amount_usd < 0)
    causes["non_token"] = sum(r.amount_usd for r in invoice if r.token_type is None and r.amount_usd >= 0)

    # What the tracker reports: every logged row, duplicates included, at its own prices.
    tracked_total = sum(cost(tracker, e.provider, e.model, t, n)
                        for e in events for t, n in e.tokens().items())
    causes["duplicate_logs"] = -sum(cost(tracker, e.provider, e.model, t, n)
                                    for e in dupes for t, n in e.tokens().items())

    # Logged calls priced at the billed rate instead of the tracker's rate.
    for e in unique:
        for t, n in e.tokens().items():
            key = (e.provider, e.model, t)
            if not n:
                continue
            diff = cost(rates, *key, n) - cost(tracker, *key, n) if key in rates else -cost(tracker, *key, n)
            causes["cache_pricing" if t in CACHE_TYPES else "price_list"] += diff

    # Usage the provider counted that we never logged, per day/model/key.
    used, logged = defaultdict(int), defaultdict(int)
    timeouts = defaultdict(int)
    logging_keys = {(e.provider, e.api_key_id) for e in unique}
    for u in usage:
        used[(u.day, u.provider, u.model, u.api_key_id, u.token_type)] += u.tokens
    for e in unique:
        base = (e.ts.date(), e.provider, e.model, e.api_key_id)
        if e.status == "timeout":
            timeouts[base] += 1
        for t, n in e.tokens().items():
            logged[(*base, t)] += n

    # Average cost of a successful logged call, used to size timed-out calls.
    spend, calls = defaultdict(float), defaultdict(int)
    for e in unique:
        if e.status == "ok":
            k = (e.provider, e.model, e.api_key_id)
            spend[k] += sum(cost(rates, e.provider, e.model, t, n) for t, n in e.tokens().items())
            calls[k] += 1

    unlogged = defaultdict(float)
    for key in set(used) | set(logged):
        day, provider, model, api_key, t = key
        delta = used.get(key, 0) - logged.get(key, 0)
        value = cost(rates, provider, model, t, delta)
        if (provider, api_key) not in logging_keys:
            causes["untagged_keys"] += value
        else:
            unlogged[(day, provider, model, api_key)] += value

    for key, value in unlogged.items():
        _, provider, model, api_key = key
        k = (provider, model, api_key)
        expected = timeouts.get(key, 0) * (spend[k] / calls[k] if calls[k] else 0.0)
        attributed = min(expected, max(value, 0.0))
        causes["timeouts"] += attributed
        causes["missing_logs"] += value - attributed

    causes["unexplained"] = (invoice_total - tracked_total) - sum(
        v for k, v in causes.items() if k != "unexplained")

    return {
        "invoice_usd": invoice_total,
        "tracked_usd": tracked_total,
        "gap_usd": invoice_total - tracked_total,
        "causes": [{"id": k, "label": CAUSES[k][0], "basis": CAUSES[k][1], "usd": causes[k]}
                   for k in CAUSES],
    }


def allocate(usage: list[UsageRow], invoice: list[InvoiceRow], events: list[CallEvent],
             key_owners: dict[str, str]) -> list[dict]:
    """Charge every invoiced token dollar to a team, or to "Unallocated".

    Order: the team tag on logged calls, then the owner of the API key for
    whatever that key used but did not log, then nobody. Team totals add up to
    the invoice exactly.
    """
    rates = billed_rates(usage, invoice)
    used = defaultdict(int)
    for u in usage:
        used[(u.day, u.provider, u.model, u.api_key_id, u.token_type)] += u.tokens
    tagged = defaultdict(lambda: defaultdict(int))
    for e in dedupe(events)[0]:
        for t, n in e.tokens().items():
            if n:
                tagged[(e.ts.date(), e.provider, e.model, e.api_key_id, t)][e.team] += n

    out = defaultdict(float)
    for key, total in used.items():
        day, provider, model, api_key, t = key
        value = cost(rates, provider, model, t, total)
        teams = tagged.get(key, {})
        logged = sum(teams.values())
        scale = min(1.0, total / logged) if logged else 0.0
        covered = 0.0
        for team, n in teams.items():
            share = value * n * scale / total if total else 0.0
            out[(day, provider, model, team or "Unallocated")] += share
            covered += share
        out[(day, provider, model, key_owners.get(api_key) or "Unallocated")] += value - covered

    # Whatever tokens do not explain (non-token charges, credits, rounding) has no
    # owner. Keep it on the day and provider it was invoiced.
    other = defaultdict(float)
    for r in invoice:
        other[(r.day, r.provider)] += r.amount_usd
    for (day, provider, _, _), value in out.items():
        other[(day, provider)] -= value
    for (day, provider), value in other.items():
        if abs(value) > 1e-9:
            out[(day, provider, "non-token and rounding", "Unallocated")] += value
    return [{"day": d, "provider": p, "model": m, "team": t, "usd": v}
            for (d, p, m, t), v in sorted(out.items()) if abs(v) > 1e-12]
