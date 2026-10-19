import httpx
import pytest

from app import config, db
from tests.conftest import DEMO, OTHER, SALES


def test_query_goes_through_backend_in_token_scope():
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", DEMO) == [{"n": len(SALES)}]
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", OTHER) == [{"n": 0}]


def test_params_are_sent_to_backend():
    rows = db.run_query("SELECT COUNT(*) AS n FROM fact_sales WHERE region = @region", DEMO, {"region": "Miền Bắc"})
    assert rows[0]["n"] == (SALES.region == "Miền Bắc").sum()


def test_safe_query_caps_rows():
    sql, rows = db.safe_query("SELECT * FROM fact_sales", DEMO)
    assert len(rows) == 200 and sql.endswith("LIMIT 200")


def test_sql_error_from_backend_is_a_value_error_for_the_llm():
    with pytest.raises(ValueError, match="no such column"):
        db.safe_query("SELECT nope FROM fact_sales", DEMO)


@pytest.mark.parametrize("token,key", [("forged-token", "backend-key"), (DEMO, "wrong-key")])
def test_rejected_token_or_key_is_a_backend_error(monkeypatch, token, key):
    monkeypatch.setattr(config, "BACKEND_API_KEY", key)
    with pytest.raises(db.BackendError, match="401"):
        db.run_query("SELECT 1", token)


def test_unreachable_backend_is_a_backend_error(monkeypatch):
    def down(request):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(db, "_client", httpx.Client(base_url="http://backend", transport=httpx.MockTransport(down)))
    with pytest.raises(db.BackendError, match="Không gọi được backend"):
        db.run_query("SELECT 1", DEMO)


def test_leading_comment_before_with_still_runs():
    sql = "-- ghi chú của LLM\nWITH t AS (SELECT region FROM fact_sales) SELECT COUNT(DISTINCT region) AS n FROM t"
    assert db.safe_query(sql, DEMO)[1] == [{"n": 3}]


def test_llm_cannot_shadow_the_scope_view():
    sql = "WITH RECURSIVE current_sales(region) AS (SELECT 'EVIL') SELECT region FROM fact_sales"
    with pytest.raises(ValueError):
        db.safe_query(sql, DEMO)
