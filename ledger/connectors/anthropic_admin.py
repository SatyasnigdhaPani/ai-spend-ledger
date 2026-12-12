"""Anthropic organization usage and cost reports. Needs an Admin API key.

Uses /v1/organizations/usage_report/messages and /cost_report, which Anthropic now
marks as legacy in favour of the Usage and Cost Analytics API.
Written from the API reference; not yet run against a real organization.
"""
from datetime import date

import httpx

from ..models import InvoiceRow, UsageRow

BASE = "https://api.anthropic.com"
TOKEN_TYPE = {
    "uncached_input_tokens": "uncached_input",
    "cache_read_input_tokens": "cache_read",
    "cache_creation.ephemeral_5m_input_tokens": "cache_write_5m",
    "cache_creation.ephemeral_1h_input_tokens": "cache_write_1h",
    "output_tokens": "output",
}


def _pages(client: httpx.Client, path: str, params: list[tuple[str, str]]):
    page = None
    while True:
        response = client.get(path, params=params + ([("page", page)] if page else []))
        response.raise_for_status()
        body = response.json()
        yield from body["data"]
        if not body.get("has_more"):
            return
        page = body["next_page"]


def parse_usage(bucket: dict) -> list[UsageRow]:
    day = date.fromisoformat(bucket["starting_at"][:10])
    rows = []
    for r in bucket["results"]:
        writes = r.get("cache_creation") or {}
        counts = {
            "uncached_input": r.get("uncached_input_tokens", 0),
            "cache_read": r.get("cache_read_input_tokens", 0),
            "cache_write_5m": writes.get("ephemeral_5m_input_tokens", 0),
            "cache_write_1h": writes.get("ephemeral_1h_input_tokens", 0),
            "output": r.get("output_tokens", 0),
        }
        rows += [UsageRow(day=day, provider="anthropic", model=r.get("model") or "",
                          workspace_id=r.get("workspace_id") or "default",
                          api_key_id=r.get("api_key_id") or "console",
                          token_type=t, tokens=n)
                 for t, n in counts.items() if n]
    return rows


def parse_cost(bucket: dict) -> list[InvoiceRow]:
    day = date.fromisoformat(bucket["starting_at"][:10])
    return [InvoiceRow(
        day=day, provider="anthropic", model=r.get("model") or "",
        workspace_id=r.get("workspace_id") or "default",
        token_type=TOKEN_TYPE.get(r.get("token_type")) if r.get("cost_type") == "tokens" else None,
        description=r.get("description") or "",
        amount_usd=float(r["amount"]) / 100,  # the API reports cents
    ) for r in bucket["results"]]


def fetch(admin_key: str, start: date, end: date, transport=None):
    headers = {"x-api-key": admin_key, "anthropic-version": "2023-06-01"}
    base = [("starting_at", f"{start}T00:00:00Z"), ("ending_at", f"{end}T00:00:00Z"),
            ("bucket_width", "1d"), ("limit", "31")]
    with httpx.Client(base_url=BASE, headers=headers, timeout=30, transport=transport) as client:
        usage = [row for b in _pages(client, "/v1/organizations/usage_report/messages",
                 base + [("group_by[]", g) for g in ("api_key_id", "workspace_id", "model")])
                 for row in parse_usage(b)]
        invoice = [row for b in _pages(client, "/v1/organizations/cost_report",
                   base + [("group_by[]", g) for g in ("description", "workspace_id")])
                   for row in parse_cost(b)]
    return usage, invoice
