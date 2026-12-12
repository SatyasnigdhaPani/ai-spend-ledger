"""Synthetic month of LLM traffic with known, planted tracking errors.

This is test data, not real billing. The generator knows the true dollar effect of
each error, so the gap report can be scored against it.

Deliberately unkind details, so the score is not trivially perfect:
  * timed-out calls are billed only sometimes, and vary widely in size;
  * some ordinary calls go unlogged on the same key and day as timeouts;
  * invoice lines are rounded to the cent, and there is a service credit.
"""
import calendar
import random
from collections import defaultdict
from datetime import date, datetime, timezone

from .models import TOKEN_TYPES, CallEvent, InvoiceRow, UsageRow
from .pricing import cost, list_prices, naive_tracker_prices

# (api_key_id, team, feature, provider, model, calls per weekday, logs its calls)
WORKLOADS = [
    ("key_support", "Support", "ticket-replies", "anthropic", "claude-sonnet-5-5", 130, True),
    ("key_support", "Support", "summaries", "anthropic", "claude-haiku-5-5", 220, True),
    ("key_search", "Search", "answer", "openai", "gpt-6.2-sol", 90, True),
    ("key_data", "Data", "sql-agent", "anthropic", "claude-opus-5-5", 40, True),
    ("key_growth", "Growth", "email-drafts", "openai", "gpt-6-luna", 160, True),
    ("key_notebook", "", "adhoc-script", "anthropic", "claude-opus-5-5", 9, False),
]
KEY_OWNERS = {"key_support": "Support", "key_search": "Search",
              "key_data": "Data", "key_growth": "Growth"}
BUDGETS = {"Support": 75.0, "Search": 45.0, "Data": 100.0, "Growth": 10.0}
STALE = {"claude-opus-5-5": 1.25}  # tracker still charges the Opus 5 price


def _call_tokens(rng: random.Random, provider: str, model: str) -> dict[str, int]:
    size = rng.lognormvariate(0, 0.6)
    big = 3.0 if "opus" in model else 1.0
    t = dict.fromkeys(TOKEN_TYPES, 0)
    t["uncached_input"] = int(2500 * size * big)
    t["output"] = int(600 * size * big)
    if rng.random() < 0.6:
        t["cache_read"] = int(9000 * size * big)
    elif rng.random() < 0.3:
        t["cache_write_5m" if rng.random() < 0.8 else "cache_write_1h"] = int(9000 * size * big)
    return t


def generate(seed: int = 7, year: int = 2026, month: int = 11, days: int | None = None):
    rng = random.Random(seed)
    prices, tracker = list_prices(), naive_tracker_prices(STALE)
    days = days or calendar.monthrange(year, month)[1]
    rates = {  # how often each error happens, different for every seed
        "timeout": rng.uniform(0.01, 0.05), "timeout_billed": rng.uniform(0.5, 0.95),
        "drop": rng.uniform(0.005, 0.04), "dupe": rng.uniform(0.005, 0.03),
    }
    used = defaultdict(int)
    events: list[CallEvent] = []
    extra: list[InvoiceRow] = []
    truth = defaultdict(float)
    request = 0

    def money(provider, model, tokens, book=prices):
        return sum(cost(book, provider, model, t, n) for t, n in tokens.items())

    def record_truth_logged(provider, model, tokens):
        for t, n in tokens.items():
            diff = cost(prices, provider, model, t, n) - cost(tracker, provider, model, t, n)
            truth["cache_pricing" if t.startswith("cache") else "price_list"] += diff

    for n in range(1, days + 1):
        day = date(year, month, n)
        weekend = 0.35 if day.weekday() >= 5 else 1.0
        for api_key, team, feature, provider, model, volume, logs in WORKLOADS:
            for _ in range(int(volume * weekend * rng.uniform(0.8, 1.2))):
                request += 1
                tokens = _call_tokens(rng, provider, model)
                timed_out = logs and rng.random() < rates["timeout"]
                billed = not timed_out or rng.random() < rates["timeout_billed"]
                if billed:
                    for t, v in tokens.items():
                        used[(day, provider, model, api_key, t)] += v
                ts = datetime(year, month, n, rng.randrange(24), rng.randrange(60), tzinfo=timezone.utc)
                common = dict(ts=ts, provider=provider, model=model, api_key_id=api_key,
                              request_id=f"req_{seed}_{request}", team=team, feature=feature)
                if not logs:
                    truth["untagged_keys"] += money(provider, model, tokens)
                elif timed_out:
                    events.append(CallEvent(status="timeout", **common))
                    if billed:
                        truth["timeouts"] += money(provider, model, tokens)
                elif rng.random() < rates["drop"]:
                    truth["missing_logs"] += money(provider, model, tokens)
                else:
                    event = CallEvent(**common, **tokens)
                    events.append(event)
                    record_truth_logged(provider, model, tokens)
                    if rng.random() < rates["dupe"]:
                        events.append(event.model_copy())
                        truth["duplicate_logs"] -= money(provider, model, tokens, tracker)
        searches = int(40 * weekend * rng.uniform(0.7, 1.3))
        extra.append(InvoiceRow(day=day, provider="anthropic", description="Web search",
                                amount_usd=searches * 10 / 1000))

    usage = [UsageRow(day=d, provider=p, model=m, api_key_id=k, token_type=t, tokens=v)
             for (d, p, m, k, t), v in sorted(used.items()) if v]
    lines = defaultdict(float)
    for u in usage:
        lines[(u.day, u.provider, u.model, u.token_type)] += cost(prices, u.provider, u.model, u.token_type, u.tokens)
    invoice = [InvoiceRow(day=d, provider=p, model=m, token_type=t, amount_usd=round(v, 2),
                          description=f"{m} {t}")
               for (d, p, m, t), v in sorted(lines.items())]
    truth["unexplained"] += sum(r.amount_usd for r in invoice) - sum(lines.values())
    truth["non_token"] += sum(r.amount_usd for r in extra)
    credit = -round(rng.uniform(1, 6), 2)
    invoice += extra
    invoice.append(InvoiceRow(day=date(year, month, days), provider="anthropic",
                              model="claude-opus-5-5", token_type="output",
                              description="Service credit", amount_usd=credit))
    truth["credits"] += credit
    return {"usage": usage, "invoice": invoice, "events": events,
            "tracker": tracker, "truth": dict(truth), "key_owners": dict(KEY_OWNERS),
            "budgets": dict(BUDGETS), "error_rates": rates}
