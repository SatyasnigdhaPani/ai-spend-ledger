"""HTTP API. Run: uvicorn ledger.api:app --port 8000"""
import hmac
import os
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import demo, focus
from .evaluate import evaluate
from .forecast import month_end
from .models import CallEvent
from .reconcile import allocate, reconcile
from .store import open_stores
from .pricing import list_prices, naive_tracker_prices
from .synth import STALE

WEB = Path(__file__).resolve().parent.parent / "web" / "dist"
state: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    state["analytics"], state["app"] = open_stores()
    if is_demo() and not state["analytics"].months():
        demo.load(state["analytics"], state["app"])
    yield


app = FastAPI(title="AI spend ledger", lifespan=lifespan)


def is_demo() -> bool:
    return os.getenv("LEDGER_DEMO", "1") == "1"


def window(month: str) -> tuple[date, date]:
    try:
        start = date.fromisoformat(f"{month}-01")
    except ValueError:
        raise HTTPException(422, "month must look like 2026-11") from None
    return start, date(start.year + start.month // 12, start.month % 12 + 1, 1)


def load(month: str):
    start, end = window(month)
    data = [state["analytics"].read(t, start, end) for t in ("usage_rows", "invoice_rows", "events")]
    if not data[1]:
        raise HTTPException(404, f"no invoice data for {month}")
    return data


def authorise(request: Request, token: str) -> None:
    """Writes need LEDGER_WRITE_TOKEN. Without one, only this machine may write."""
    expected = os.getenv("LEDGER_WRITE_TOKEN")
    if expected:
        if not hmac.compare_digest(token.encode(), expected.encode()):
            raise HTTPException(401, "bad token")
    elif request.client and request.client.host not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(403, "set LEDGER_WRITE_TOKEN to allow remote writes")


@app.get("/api/months")
def months():
    return {"months": state["analytics"].months(),
            "storage": [state["analytics"].name, state["app"].name],
            "synthetic": is_demo()}


@app.get("/api/summary")
def summary(month: str):
    usage, invoice, events = load(month)
    # The price list being audited. The demo tracker is wrong on purpose.
    tracker = naive_tracker_prices(STALE) if is_demo() else list_prices()
    result = reconcile(usage, invoice, events, tracker)
    charges = allocate(usage, invoice, events, state["app"].owners())

    teams, daily, models = defaultdict(float), defaultdict(float), defaultdict(float)
    by_day_team = defaultdict(lambda: defaultdict(float))
    for row in charges:
        teams[row["team"]] += row["usd"]
        daily[row["day"]] += row["usd"]
        models[row["model"]] += row["usd"]
        by_day_team[row["day"]][row["team"]] += row["usd"]

    as_of = max(daily)
    budgets = state["app"].budgets()
    team_rows = []
    for team, spent in sorted(teams.items(), key=lambda kv: -kv[1]):
        history = {d: values.get(team, 0.0) for d, values in by_day_team.items()}
        team_rows.append({"team": team, "spent": spent, "budget": budgets.get(team),
                          "projected": month_end(history, as_of)["projected"]})
    forecast = month_end(dict(daily), as_of)
    return {
        "month": month, "as_of": as_of, **result, "forecast": forecast, "teams": team_rows,
        "daily": [{"day": d, **by_day_team[d]} for d in sorted(by_day_team)],
        "models": [{"model": m, "usd": v} for m, v in sorted(models.items(), key=lambda kv: -kv[1])],
    }


@app.get("/api/focus", response_class=PlainTextResponse)
def focus_csv(month: str):
    usage, invoice, _ = load(month)
    return PlainTextResponse(focus.to_csv(focus.rows(invoice, usage)), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="focus-{month}.csv"'})


@lru_cache(maxsize=1)
def _evaluation():
    return evaluate(seeds=range(100, 120))


@app.get("/api/evaluation")
def evaluation():
    return _evaluation()


@app.post("/api/events", status_code=201)
def add_events(events: list[CallEvent], request: Request, x_ledger_token: str = Header("")):
    authorise(request, x_ledger_token)
    if len(events) > 1000:
        raise HTTPException(413, "send at most 1000 events at a time")
    state["analytics"].insert("events", events)
    return {"stored": len(events)}


class Budget(BaseModel):
    monthly_usd: float = Field(ge=0, le=1e9)


@app.put("/api/budgets/{team}")
def set_budget(team: str, budget: Budget, request: Request, x_ledger_token: str = Header("")):
    authorise(request, x_ledger_token)
    state["app"].set_budget(team, budget.monthly_usd)
    return {"team": team, "monthly_usd": budget.monthly_usd}


if WEB.exists():  # the built dashboard, served by the same process
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
