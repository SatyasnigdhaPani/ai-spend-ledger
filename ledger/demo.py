"""Load synthetic data: a full November 2026 and December up to the 11th."""
from datetime import date

from .store import open_stores, replace_provider_data
from .synth import generate

# The tracker price book the demo "organization" uses lives in synth.STALE.
MONTHS = [(7, 2026, 11, None), (11, 2026, 12, 11)]


def load(analytics, app) -> None:
    for seed, year, month, days in MONTHS:
        data = generate(seed=seed, year=year, month=month, days=days)
        start = date(year, month, 1)
        end = date(year + month // 12, month % 12 + 1, 1)
        for provider in ("anthropic", "openai"):
            replace_provider_data(analytics, provider, start, end,
                                  [u for u in data["usage"] if u.provider == provider],
                                  [r for r in data["invoice"] if r.provider == provider])
            analytics.delete("events", provider, start, end)
        analytics.insert("events", data["events"])
        for key, team in data["key_owners"].items():
            app.set_owner(key, team)
        for team, amount in data["budgets"].items():
            app.set_budget(team, amount)


if __name__ == "__main__":
    analytics, app = open_stores()
    load(analytics, app)
    print(f"Loaded demo months {analytics.months()} into {analytics.name} and {app.name}")
