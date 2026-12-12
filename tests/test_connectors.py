"""Parsers are checked against responses shaped like the API reference examples."""
from datetime import date
from types import SimpleNamespace as NS

import httpx
import pytest

from ledger.connectors import anthropic_admin, openai_admin
from ledger.sdk import Tracker, usage_from_response


def test_anthropic_cost_is_converted_from_cents_and_pages_are_followed():
    def handler(request):
        if "usage_report" in request.url.path:
            return httpx.Response(200, json={"data": [{"starting_at": "2026-11-01T00:00:00Z", "results": [{
                "model": "claude-opus-5-5", "api_key_id": "k", "uncached_input_tokens": 1500,
                "cache_read_input_tokens": 200, "output_tokens": 500,
                "cache_creation": {"ephemeral_5m_input_tokens": 7, "ephemeral_1h_input_tokens": 0}}]}],
                "has_more": False, "next_page": None})
        second = "page" in request.url.params
        return httpx.Response(200, json={"data": [{"starting_at": "2026-11-01T00:00:00Z", "results": [{
            "amount": "123.45", "cost_type": "tokens", "token_type": "output_tokens",
            "model": "claude-opus-5-5"}]}], "has_more": not second, "next_page": None if second else "p2"})

    usage, invoice = anthropic_admin.fetch("key", date(2026, 11, 1), date(2026, 11, 2),
                                           transport=httpx.MockTransport(handler))
    assert {u.token_type: u.tokens for u in usage} == {
        "uncached_input": 1500, "cache_read": 200, "cache_write_5m": 7, "output": 500}
    assert [round(r.amount_usd, 4) for r in invoice] == [1.2345, 1.2345]


def test_openai_input_tokens_are_not_counted_twice():
    rows = openai_admin.parse_usage({"start_time": 1793491200, "results": [{
        "model": "gpt-6.2-sol", "input_tokens": 1000, "input_cached_tokens": 400,
        "input_cache_write_tokens": 100, "output_tokens": 50}]})
    assert {r.token_type: r.tokens for r in rows} == {
        "uncached_input": 500, "cache_read": 400, "cache_write_5m": 100, "output": 50}


def test_openai_unrecognised_line_item_is_kept_as_non_token_charge():
    [row] = openai_admin.parse_cost({"start_time": 1793491200, "results": [
        {"line_item": "web search tool calls", "amount": {"value": 1.5, "currency": "usd"}}]})
    assert row.token_type is None and row.amount_usd == 1.5


def test_usage_is_read_from_both_providers():
    _, claude = usage_from_response(NS(usage=NS(input_tokens=10, output_tokens=5,
                                                cache_read_input_tokens=90, cache_creation=None,
                                                cache_creation_input_tokens=3)))
    assert claude["uncached_input"] == 10 and claude["cache_read"] == 90 and claude["cache_write_5m"] == 3
    provider, oai = usage_from_response(NS(usage=NS(
        prompt_tokens=100, completion_tokens=5, prompt_tokens_details=NS(cached_tokens=60))))
    assert provider == "openai" and oai["uncached_input"] == 40 and oai["cache_read"] == 60


def test_tracker_logs_timeouts_and_never_breaks_the_call():
    class APITimeoutError(Exception):
        pass

    def slow(**_):
        raise APITimeoutError()

    seen = []
    with pytest.raises(APITimeoutError):
        Tracker("k", seen.append).call(slow, team="Data", feature="x", model="claude-opus-5-5")
    assert seen[0].status == "timeout"

    def broken_sink(_):
        raise RuntimeError("ledger is down")

    ok = NS(id="m1", usage=NS(input_tokens=1, output_tokens=1))
    assert Tracker("k", broken_sink).call(lambda **_: ok, team="Data", feature="x") is ok
