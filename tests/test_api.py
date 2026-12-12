import os

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["LEDGER_DATA"] = str(tmp_path_factory.mktemp("data"))
    import importlib

    from ledger import api, store
    importlib.reload(store)
    importlib.reload(api)
    with TestClient(api.app) as c:
        yield c


def test_summary_is_consistent(client):
    months = client.get("/api/months").json()["months"]
    assert months == ["2026-11", "2026-12"]
    body = client.get("/api/summary", params={"month": "2026-11"}).json()
    assert sum(t["spent"] for t in body["teams"]) == pytest.approx(body["invoice_usd"])
    assert sum(c["usd"] for c in body["causes"]) == pytest.approx(body["gap_usd"])


def test_reimport_does_not_duplicate(client):
    from ledger import api, demo
    before = client.get("/api/summary", params={"month": "2026-11"}).json()["invoice_usd"]
    demo.load(api.state["analytics"], api.state["app"])
    after = client.get("/api/summary", params={"month": "2026-11"}).json()["invoice_usd"]
    assert after == pytest.approx(before)


def test_bad_month_and_write_token(client, monkeypatch):
    assert client.get("/api/summary", params={"month": "nope"}).status_code == 422
    assert client.get("/api/summary", params={"month": "2020-01"}).status_code == 404
    monkeypatch.setenv("LEDGER_WRITE_TOKEN", "secret")
    assert client.put("/api/budgets/Data", json={"monthly_usd": 1}).status_code == 401
    ok = client.put("/api/budgets/Data", json={"monthly_usd": 500}, headers={"X-Ledger-Token": "secret"})
    assert ok.status_code == 200
