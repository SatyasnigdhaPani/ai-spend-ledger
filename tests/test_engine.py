import json
from datetime import date, datetime, timezone

import pytest

from ledger import focus
from ledger.forecast import month_end
from ledger.models import CallEvent, InvoiceRow, UsageRow
from ledger.pricing import list_prices
from ledger.reconcile import allocate, reconcile
from ledger.synth import generate

DAY = date(2026, 11, 3)
MODEL = "claude-opus-5-5"


def usage(token_type, tokens, key="k1"):
    return UsageRow(day=DAY, provider="anthropic", model=MODEL, api_key_id=key,
                    token_type=token_type, tokens=tokens)


def line(token_type, usd):
    return InvoiceRow(day=DAY, provider="anthropic", model=MODEL, token_type=token_type, amount_usd=usd)


def event(rid="r1", key="k1", **tokens):
    return CallEvent(ts=datetime(2026, 11, 3, 12, tzinfo=timezone.utc), provider="anthropic",
                     model=MODEL, api_key_id=key, request_id=rid, team="Support", **tokens)


def causes(result):
    return {c["id"]: c["usd"] for c in result["causes"]}


def test_complete_and_correct_logging_leaves_no_gap():
    result = reconcile([usage("output", 1_000_000)], [line("output", 20.0)],
                       [event(output=1_000_000)], list_prices())
    assert result["gap_usd"] == pytest.approx(0)
    assert all(v == pytest.approx(0) for v in causes(result).values())


def test_duplicate_and_unlogged_key_are_separated():
    result = reconcile(
        [usage("output", 1_000_000), usage("output", 500_000, key="script")], [line("output", 30.0)],
        [event(output=1_000_000), event(output=1_000_000)], list_prices())
    found = causes(result)
    assert found["duplicate_logs"] == pytest.approx(-20)
    assert found["untagged_keys"] == pytest.approx(10)
    assert found["unexplained"] == pytest.approx(0)


@pytest.mark.parametrize("seed", range(5))
def test_causes_always_add_up_to_the_gap(seed):
    data = generate(seed=seed, days=10)
    result = reconcile(data["usage"], data["invoice"], data["events"], data["tracker"])
    assert sum(causes(result).values()) == pytest.approx(result["gap_usd"])


def test_planted_errors_are_recovered():
    data = generate(seed=3, days=20)
    found = causes(reconcile(data["usage"], data["invoice"], data["events"], data["tracker"]))
    for cause in ("untagged_keys", "duplicate_logs", "cache_pricing", "non_token", "credits"):
        assert found[cause] == pytest.approx(data["truth"][cause], rel=0.02, abs=0.05), cause


def test_allocation_adds_up_to_the_invoice():
    data = generate(seed=4, days=10)
    charges = allocate(data["usage"], data["invoice"], data["events"], data["key_owners"])
    assert sum(c["usd"] for c in charges) == pytest.approx(sum(r.amount_usd for r in data["invoice"]))


def test_focus_rows_keep_the_total_and_token_fields():
    data = generate(seed=4, days=5)
    rows = focus.rows(data["invoice"], data["usage"])
    assert sum(r["BilledCost"] for r in rows) == pytest.approx(
        sum(r.amount_usd for r in data["invoice"]), abs=1e-3)
    details = [json.loads(r["SkuPriceDetails"]) for r in rows if r["ConsumedUnit"] == "Tokens"]
    assert {d["TokenCacheAction"] for d in details} <= {"Uncached", "Read", "Write"}
    assert {d["TokenDirection"] for d in details} == {"Input", "Output"}


def test_forecast_extends_the_recent_daily_rate():
    daily = {date(2026, 12, d): 10.0 for d in range(1, 11)}
    assert month_end(daily, date(2026, 12, 10))["projected"] == pytest.approx(310)


def test_charges_without_tokens_stay_on_their_own_day():
    def search(day, amount):
        return InvoiceRow(day=date(2026, 11, day), provider="anthropic", description="Web search",
                          amount_usd=amount)

    charges = allocate([usage("output", 1_000_000)],
                       [line("output", 20.0), search(3, 1.0), search(9, 2.0), search(20, -0.5)], [], {})
    daily = {}
    for c in charges:
        daily[c["day"].day] = daily.get(c["day"].day, 0.0) + c["usd"]
    assert daily == pytest.approx({3: 21.0, 9: 2.0, 20: -0.5})
