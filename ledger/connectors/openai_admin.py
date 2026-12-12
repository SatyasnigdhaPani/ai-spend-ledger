"""OpenAI organization usage and costs. Needs an Admin key.

Covers completions usage only. Written from the API reference; not yet run against
a real organization. In particular the format of cost `line_item` strings is an
assumption ("<model>, <kind>"): anything that does not match is kept as a
non-token charge with its original text, so check it on your first import.
"""
from datetime import date, datetime, timezone

import httpx

from ..models import InvoiceRow, UsageRow

BASE = "https://api.openai.com"
KINDS = {"input": "uncached_input", "cached input": "cache_read",
         "cache write": "cache_write_5m", "output": "output"}


def _epoch(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


def _day(seconds: int) -> date:
    return datetime.fromtimestamp(seconds, timezone.utc).date()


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
    rows = []
    for r in bucket["results"]:
        read = r.get("input_cached_tokens", 0) or 0
        write = r.get("input_cache_write_tokens", 0) or 0
        counts = {"uncached_input": r.get("input_tokens", 0) - read - write,  # input includes both
                  "cache_read": read, "cache_write_5m": write, "output": r.get("output_tokens", 0)}
        rows += [UsageRow(day=_day(bucket["start_time"]), provider="openai",
                          model=r.get("model") or "", workspace_id=r.get("project_id") or "default",
                          api_key_id=r.get("api_key_id") or "unknown", token_type=t, tokens=n)
                 for t, n in counts.items() if n]
    return rows


def parse_cost(bucket: dict) -> list[InvoiceRow]:
    rows = []
    for r in bucket["results"]:
        line = r.get("line_item") or ""
        model, _, kind = line.rpartition(", ")
        token_type = KINDS.get(kind.strip().lower()) if model else None
        rows.append(InvoiceRow(
            day=_day(bucket["start_time"]), provider="openai", model=model if token_type else "",
            workspace_id=r.get("project_id") or "default", token_type=token_type,
            description=line, amount_usd=float(r["amount"]["value"])))
    return rows


def fetch(admin_key: str, start: date, end: date, transport=None):
    headers = {"Authorization": f"Bearer {admin_key}"}
    base = [("start_time", str(_epoch(start))), ("end_time", str(_epoch(end))),
            ("bucket_width", "1d"), ("limit", "31")]
    with httpx.Client(base_url=BASE, headers=headers, timeout=30, transport=transport) as client:
        usage = [row for b in _pages(client, "/v1/organization/usage/completions",
                 base + [("group_by", g) for g in ("project_id", "api_key_id", "model")])
                 for row in parse_usage(b)]
        invoice = [row for b in _pages(client, "/v1/organization/costs",
                   base + [("group_by", g) for g in ("project_id", "line_item")])
                   for row in parse_cost(b)]
    return usage, invoice
