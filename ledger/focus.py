"""Export invoice lines as FOCUS 1.5 Cost and Usage rows.

This fills a subset of the columns and has not been run through the official
FOCUS validator, so do not call the output "FOCUS conformant".
Spec: https://focus.finops.org/docs/specification/v1-5/
"""
import calendar
import csv
import io
import json
from collections import defaultdict
from datetime import date, timedelta

from .models import InvoiceRow, UsageRow
from .pricing import PriceBook, list_prices

DIRECTION_CACHE = {
    "uncached_input": ("Input", "Uncached"),
    "cache_read": ("Input", "Read"),
    "cache_write_5m": ("Input", "Write"),
    "cache_write_1h": ("Input", "Write"),
    "output": ("Output", "Uncached"),
}
PROVIDERS = {"anthropic": ("Anthropic", "Claude API"), "openai": ("OpenAI", "OpenAI API")}
COLUMNS = [
    "BilledCost", "EffectiveCost", "ListCost", "ContractedCost", "BillingCurrency",
    "BillingAccountId", "SubAccountId", "BillingPeriodStart", "BillingPeriodEnd",
    "ChargePeriodStart", "ChargePeriodEnd", "ChargeCategory", "ChargeDescription",
    "ServiceProviderName", "InvoiceIssuerName", "ServiceName", "ServiceCategory",
    "ConsumedQuantity", "ConsumedUnit", "PricingQuantity", "PricingUnit",
    "SkuId", "SkuPriceId", "SkuPriceDetails",
]


def _stamp(d: date) -> str:
    return f"{d.isoformat()}T00:00:00Z"


def rows(invoice: list[InvoiceRow], usage: list[UsageRow], account_id: str = "demo-org",
         prices: PriceBook | None = None) -> list[dict]:
    prices = prices or list_prices()
    tokens = defaultdict(int)
    for u in usage:
        tokens[(u.day, u.provider, u.model, u.workspace_id, u.token_type)] += u.tokens
    total = defaultdict(int)
    for (day, provider, model, _, t), n in tokens.items():
        total[(day, provider, model, t)] += n

    # Invoice lines may not be split by workspace; share them out by tokens.
    split = []
    for line in invoice:
        key = (line.day, line.provider, line.model, line.token_type)
        parts = [(ws, n) for (d, p, m, ws, t), n in tokens.items() if (d, p, m, t) == key]
        if line.token_type and line.amount_usd >= 0 and total.get(key):
            split += [(line, ws, n, line.amount_usd * n / total[key]) for ws, n in parts]
        else:
            split.append((line, line.workspace_id, None, line.amount_usd))

    out = []
    for line, workspace, quantity, amount in split:
        first = line.day.replace(day=1)
        after = first + timedelta(days=calendar.monthrange(first.year, first.month)[1])
        provider, service = PROVIDERS.get(line.provider, (line.provider, line.provider))
        rate = prices.get((line.provider, line.model, line.token_type))
        details = {}
        if line.model:
            details["ModelId"] = line.model
            details["ModelDeveloper"] = provider
        if quantity is not None:
            details["TokenDirection"], details["TokenCacheAction"] = DIRECTION_CACHE[line.token_type]
        credit = line.amount_usd < 0
        list_cost = amount if quantity is None or rate is None else quantity * rate / 1_000_000
        out.append({
            "BilledCost": round(amount, 6), "EffectiveCost": round(amount, 6),
            "ListCost": round(list_cost, 6), "ContractedCost": round(amount, 6),
            "BillingCurrency": "USD", "BillingAccountId": account_id, "SubAccountId": workspace,
            "BillingPeriodStart": _stamp(first), "BillingPeriodEnd": _stamp(after),
            "ChargePeriodStart": _stamp(line.day),
            "ChargePeriodEnd": _stamp(line.day + timedelta(days=1)),
            "ChargeCategory": "Credit" if credit else "Usage",
            "ChargeDescription": line.description or f"{line.model} {line.token_type}",
            "ServiceProviderName": provider, "InvoiceIssuerName": provider,
            "ServiceName": service, "ServiceCategory": "AI and Machine Learning",
            "ConsumedQuantity": quantity, "ConsumedUnit": "Tokens" if quantity is not None else None,
            "PricingQuantity": quantity / 1_000_000 if quantity is not None else None,
            "PricingUnit": "1000000 Tokens" if quantity is not None else None,
            "SkuId": line.model or line.description,
            "SkuPriceId": f"{line.model}:{line.token_type}" if line.token_type else line.description,
            "SkuPriceDetails": json.dumps(details) if details else None,
        })
    return out


def to_csv(focus_rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(focus_rows)
    return buf.getvalue()
