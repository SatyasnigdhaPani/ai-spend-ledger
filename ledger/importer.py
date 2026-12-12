"""Import real provider data.

  ANTHROPIC_ADMIN_KEY=... python -m ledger.importer anthropic 2026-12-01 2026-12-12
  OPENAI_ADMIN_KEY=...    python -m ledger.importer openai    2026-12-01 2026-12-12

The end date is exclusive. Running it twice replaces the window.
"""
import os
import sys
from datetime import date

from .connectors import anthropic_admin, openai_admin
from .store import open_stores, replace_provider_data

PROVIDERS = {"anthropic": (anthropic_admin, "ANTHROPIC_ADMIN_KEY"),
             "openai": (openai_admin, "OPENAI_ADMIN_KEY")}


def main(argv: list[str]) -> None:
    if len(argv) != 3 or argv[0] not in PROVIDERS:
        sys.exit(__doc__)
    connector, variable = PROVIDERS[argv[0]]
    key = os.getenv(variable)
    if not key:
        sys.exit(f"Set {variable} first.")
    start, end = date.fromisoformat(argv[1]), date.fromisoformat(argv[2])
    if (end - start).days > 31 or end <= start:
        sys.exit("Give a window of 1 to 31 days.")
    usage, invoice = connector.fetch(key, start, end)
    analytics, _ = open_stores()
    replace_provider_data(analytics, argv[0], start, end, usage, invoice)
    print(f"Imported {len(usage)} usage rows and {len(invoice)} invoice lines.")


if __name__ == "__main__":
    main(sys.argv[1:])
