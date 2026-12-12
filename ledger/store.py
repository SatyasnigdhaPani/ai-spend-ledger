"""Storage.

App data (key owners, budgets):   PostgreSQL if DATABASE_URL is set, else SQLite.
Usage, invoice and call rows:     ClickHouse if CLICKHOUSE_URL is set, else DuckDB.
"""
import os
import sqlite3
import threading
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from .models import CallEvent, InvoiceRow, UsageRow

DATA = Path(os.getenv("LEDGER_DATA", Path(__file__).resolve().parent.parent / "data"))

COLUMNS = {
    "usage_rows": ["day", "provider", "model", "workspace_id", "api_key_id", "token_type", "tokens"],
    "invoice_rows": ["day", "provider", "model", "workspace_id", "token_type", "description", "amount_usd"],
    "events": ["ts", "provider", "model", "api_key_id", "request_id", "workspace_id", "team",
               "feature", "status", "uncached_input", "cache_read", "cache_write_5m",
               "cache_write_1h", "output"],
}
MODELS = {"usage_rows": UsageRow, "invoice_rows": InvoiceRow, "events": CallEvent}
DUCK_TYPES = {"day": "DATE", "ts": "TIMESTAMP", "amount_usd": "DOUBLE", "tokens": "BIGINT",
              "uncached_input": "BIGINT", "cache_read": "BIGINT", "cache_write_5m": "BIGINT",
              "cache_write_1h": "BIGINT", "output": "BIGINT"}
NULLABLE = {"token_type"}


def _values(table: str, row) -> list:
    out = []
    for c in COLUMNS[table]:
        v = getattr(row, c)
        if isinstance(v, datetime):  # stored as naive UTC
            v = v.astimezone(timezone.utc).replace(tzinfo=None) if v.tzinfo else v
        out.append(v)
    return out


def _load(table: str, values) -> object:
    record = dict(zip(COLUMNS[table], values))
    if "ts" in record:
        record["ts"] = record["ts"].replace(tzinfo=timezone.utc)
    return MODELS[table](**record)


class DuckAnalytics:
    name = "DuckDB"

    def __init__(self, path: str):
        self.db, self.lock = duckdb.connect(path), threading.Lock()
        for table, cols in COLUMNS.items():
            spec = ", ".join(f"{c} {DUCK_TYPES.get(c, 'VARCHAR')}" for c in cols)
            self.db.execute(f"CREATE TABLE IF NOT EXISTS {table} ({spec})")

    def insert(self, table: str, rows: list) -> None:
        if not rows:
            return
        marks = ", ".join("?" * len(COLUMNS[table]))
        with self.lock:
            self.db.execute("BEGIN")
            self.db.executemany(f"INSERT INTO {table} VALUES ({marks})",
                                [_values(table, r) for r in rows])
            self.db.execute("COMMIT")

    def delete(self, table: str, provider: str, start: date, end: date) -> None:
        column = "CAST(ts AS DATE)" if table == "events" else "day"
        with self.lock:
            self.db.execute(f"DELETE FROM {table} WHERE provider = ? AND {column} >= ? AND {column} < ?",
                            [provider, start, end])

    def read(self, table: str, start: date, end: date) -> list:
        column = "CAST(ts AS DATE)" if table == "events" else "day"
        with self.lock:
            found = self.db.execute(
                f"SELECT {', '.join(COLUMNS[table])} FROM {table} WHERE {column} >= ? AND {column} < ?",
                [start, end]).fetchall()
        return [_load(table, v) for v in found]

    def months(self) -> list[str]:
        with self.lock:
            found = self.db.execute(
                "SELECT DISTINCT strftime(day, '%Y-%m') AS m FROM invoice_rows ORDER BY m").fetchall()
        return [m for (m,) in found]


class ClickHouseAnalytics:
    name = "ClickHouse"

    def __init__(self, url: str):
        import clickhouse_connect

        self.db = clickhouse_connect.get_client(dsn=url)
        self.lock = threading.Lock()  # one client session cannot run queries concurrently
        types = {"DATE": "Date", "TIMESTAMP": "DateTime64(3, 'UTC')", "DOUBLE": "Float64",
                 "BIGINT": "UInt64", "VARCHAR": "String"}
        for table, cols in COLUMNS.items():
            spec = ", ".join(
                f"{c} " + (f"Nullable({types[DUCK_TYPES.get(c, 'VARCHAR')]})" if c in NULLABLE
                           else types[DUCK_TYPES.get(c, "VARCHAR")]) for c in cols)
            order = "(provider, ts, request_id)" if table == "events" else "(provider, day, model)"
            # Plain MergeTree on purpose: duplicate events are evidence, not something to merge away.
            self.db.command(f"CREATE TABLE IF NOT EXISTS {table} ({spec}) ENGINE = MergeTree ORDER BY {order}")

    def insert(self, table: str, rows: list) -> None:
        if rows:
            values = [_values(table, r) for r in rows]
            if table == "events":
                values = [[v[0].replace(tzinfo=timezone.utc), *v[1:]] for v in values]
            with self.lock:
                self.db.insert(table, values, column_names=COLUMNS[table])

    def _where(self, table: str) -> str:
        column = "toDate(ts)" if table == "events" else "day"
        return f"{column} >= {{start:Date}} AND {column} < {{end:Date}}"

    def delete(self, table: str, provider: str, start: date, end: date) -> None:
        with self.lock:
            self.db.command(f"DELETE FROM {table} WHERE provider = {{p:String}} AND {self._where(table)}",
                            parameters={"p": provider, "start": start, "end": end})

    def read(self, table: str, start: date, end: date) -> list:
        with self.lock:
            found = self.db.query(
                f"SELECT {', '.join(COLUMNS[table])} FROM {table} WHERE {self._where(table)}",
                parameters={"start": start, "end": end}).result_rows
        return [_load(table, v) for v in found]

    def months(self) -> list[str]:
        with self.lock:
            found = self.db.query(
                "SELECT DISTINCT formatDateTime(day, '%Y-%m') AS m FROM invoice_rows ORDER BY m").result_rows
        return [m for (m,) in found]


class AppStore:
    def __init__(self, url: str | None, sqlite_path: str):
        self.lock = threading.Lock()
        if url:
            import psycopg

            self.name, self.mark = "PostgreSQL", "%s"
            self.db = psycopg.connect(url, autocommit=True)
        else:
            self.name, self.mark = "SQLite", "?"
            self.db = sqlite3.connect(sqlite_path, check_same_thread=False, isolation_level=None)
        self._run("CREATE TABLE IF NOT EXISTS key_owners (api_key_id TEXT PRIMARY KEY, team TEXT NOT NULL)")
        self._run("CREATE TABLE IF NOT EXISTS budgets (team TEXT PRIMARY KEY, monthly_usd DOUBLE PRECISION NOT NULL)")

    def _run(self, sql: str, params=()):
        with self.lock:
            cursor = self.db.execute(sql.replace("?", self.mark), params)
            return cursor.fetchall() if cursor.description else []

    def set_owner(self, api_key_id: str, team: str) -> None:
        self._run("INSERT INTO key_owners VALUES (?, ?) ON CONFLICT (api_key_id) "
                  "DO UPDATE SET team = excluded.team", (api_key_id, team))

    def set_budget(self, team: str, monthly_usd: float) -> None:
        self._run("INSERT INTO budgets VALUES (?, ?) ON CONFLICT (team) "
                  "DO UPDATE SET monthly_usd = excluded.monthly_usd", (team, monthly_usd))

    def owners(self) -> dict[str, str]:
        return dict(self._run("SELECT api_key_id, team FROM key_owners"))

    def budgets(self) -> dict[str, float]:
        return dict(self._run("SELECT team, monthly_usd FROM budgets"))


def open_stores():
    DATA.mkdir(parents=True, exist_ok=True)
    clickhouse = os.getenv("CLICKHOUSE_URL")
    analytics = ClickHouseAnalytics(clickhouse) if clickhouse else DuckAnalytics(str(DATA / "usage.duckdb"))
    return analytics, AppStore(os.getenv("DATABASE_URL"), str(DATA / "app.db"))


def replace_provider_data(analytics, provider: str, start: date, end: date,
                          usage: list, invoice: list) -> None:
    """Re-running an import for the same window must not duplicate rows."""
    for table, rows in (("usage_rows", usage), ("invoice_rows", invoice)):
        analytics.delete(table, provider, start, end)
        analytics.insert(table, rows)
