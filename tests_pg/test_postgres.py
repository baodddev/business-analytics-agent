import json
from datetime import date

import pytest
import sqlalchemy
from fastapi.testclient import TestClient

from app import agent, db, report
from app.main import app
from app.tools import make_chart
from tests_pg.conftest import DATASET_A, DATASET_B, PG_UP, SEED_A, TENANT_A, TENANT_B

pytestmark = pytest.mark.skipif(not PG_UP, reason="Postgres not running: docker compose -f tests_pg/docker-compose.yml up -d --wait")

A = db.Scope(TENANT_A, (DATASET_A,))
B = db.Scope(TENANT_B, (DATASET_B,))
SCOPE_A = {"tenant_id": str(TENANT_A), "dataset_ids": [str(DATASET_A)]}
KEY = {"X-API-Key": "test-key"}
client = TestClient(app, raise_server_exceptions=False)


def sse_events(body: str) -> list[tuple[str, dict]]:
    # Same as tests/test_api.py; copied so this suite never loads the SQLite conftest.
    events = []
    for block in body.strip().split("\n\n"):
        event, data = block.split("\n", 1)
        events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def test_runs_on_postgres():
    assert db.DIALECT == "postgres"


def test_scope_sees_only_current_version_of_own_dataset():
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", scope=A) == [{"n": 3000}]


def test_foreign_dataset_returns_nothing():  # tenant A asking for B's dataset
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", scope=db.Scope(TENANT_A, (DATASET_B,))) == [{"n": 0}]


def test_unscoped_agent_role_sees_nothing():  # no SET LOCAL -> RLS hides every row
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales") == [{"n": 0}]


def test_agent_role_cannot_call_set_config():
    with pytest.raises(sqlalchemy.exc.ProgrammingError, match="permission denied"):
        db.run_query("SELECT set_config('app.tenant_id', :t, false)", {"t": str(TENANT_B)}, scope=A)


def test_agent_role_is_read_only():
    with pytest.raises(sqlalchemy.exc.DBAPIError, match="read-only|permission denied"):
        db.run_query("INSERT INTO datasets(id, tenant_id) VALUES (gen_random_uuid(), gen_random_uuid())")


def test_schema_text_per_tenant():
    assert "Hà Nội" in agent.schema_text(B) and "Hà Nội" not in agent.schema_text(A)


def test_report_kpis_match_pandas():
    rep = report.build_report(date(2024, 1, 1), date(2024, 3, 31), None, scope=A)
    d = SEED_A[(SEED_A.txn_date >= "2024-01-01") & (SEED_A.txn_date <= "2024-03-31")]
    assert rep["kpis"]["orders"] == len(d) and rep["kpis"]["revenue"] == pytest.approx(d.revenue.sum(), abs=0.01)


def test_chart_rows_serialize():  # Postgres returns Decimal/date; the SSE stream json.dumps chart rows as-is
    msg = make_chart.invoke(
        {"type": "tool_call", "name": "make_chart", "id": "1", "args": {
            "type": "line", "title": "t", "x": "txn_date", "y": "revenue",
            "query": "SELECT txn_date, SUM(revenue) AS revenue FROM fact_sales GROUP BY txn_date ORDER BY txn_date"}},
        config={"configurable": {"scope": A}})
    chart = msg.artifact["chart"]
    assert chart["data"][0]["txn_date"] == "2024-01-01" and isinstance(chart["data"][0]["revenue"], float)
    json.dumps(chart)


def test_chat_stream_on_postgres():
    events = sse_events(client.post("/chat/stream", json={"message": "x", "scope": SCOPE_A}, headers=KEY).text)
    assert events[-1][0] == "done" and "3000" in events[-1][1]["answer"]


def test_postgres_requires_scope():
    r = client.post("/chat", json={"message": "x"}, headers=KEY)
    assert r.status_code == 400


def test_interval_column_charts():  # age() returns an interval (timedelta); used to crash the SSE json.dumps
    msg = make_chart.invoke(
        {"type": "tool_call", "name": "make_chart", "id": "1", "args": {
            "type": "bar", "title": "t", "x": "region", "y": "a",
            "query": "SELECT region, age(DATE '2025-01-01', MIN(txn_date)) AS a FROM fact_sales GROUP BY region"}},
        config={"configurable": {"scope": A}})
    json.dumps(msg.artifact["chart"])
