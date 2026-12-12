"""List prices in USD per million tokens, checked on 2026-12-12.

Sources:
  https://platform.claude.com/docs/en/about-claude/pricing
  https://developers.openai.com/api/docs/pricing

Not modelled: batch and fast tiers, data-residency multipliers, long-context tiers.
The gap report does not depend on this book being right about what you were billed:
billed rates are derived from the invoice. This book is only what "your tracker" assumes.
"""

# model: (uncached input, cache read, cache write 5m/30m, cache write 1h/12h, output)
_TABLE = {
    ("anthropic", "claude-opus-5-5"): (4.00, 0.20, 5.00, 8.00, 20.00),
    ("anthropic", "claude-sonnet-5-5"): (2.00, 0.10, 2.50, 4.00, 10.00),
    ("anthropic", "claude-haiku-5-5"): (0.10, 0.01, 0.125, 0.20, 0.50),
    ("openai", "gpt-6.2-sol"): (2.00, 0.10, 2.50, 5.00, 10.00),
    ("openai", "gpt-6-luna"): (0.10, 0.01, 0.125, 0.25, 0.50),
}
_ORDER = ("uncached_input", "cache_read", "cache_write_5m", "cache_write_1h", "output")

PriceBook = dict[tuple[str, str, str], float]


def list_prices() -> PriceBook:
    return {(p, m, t): r for (p, m), rates in _TABLE.items() for t, r in zip(_ORDER, rates)}


def naive_tracker_prices(stale: dict[str, float] | None = None) -> PriceBook:
    """A typical home-grown tracker: cached tokens priced as normal input, and
    optionally a stale multiplier for some models."""
    book = list_prices()
    for provider, model in _TABLE:
        for t in ("cache_read", "cache_write_5m", "cache_write_1h"):
            book[(provider, model, t)] = book[(provider, model, "uncached_input")]
    for model, factor in (stale or {}).items():
        for key in list(book):
            if key[1] == model:
                book[key] *= factor
    return book


def cost(book: PriceBook, provider: str, model: str, token_type: str, tokens: int) -> float:
    rate = book.get((provider, model, token_type))
    return 0.0 if rate is None else tokens * rate / 1_000_000
