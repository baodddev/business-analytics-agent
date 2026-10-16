from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy.exc import OperationalError

from app import db
from tests.conftest import DEMO, OTHER, SALES


def test_connection_is_read_only():
    with pytest.raises(OperationalError, match="readonly"):
        db.run_query("DELETE FROM fact_sales")
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales") == [{"n": len(SALES)}]


def test_safe_query_caps_rows():
    sql, rows = db.safe_query("SELECT * FROM fact_sales")
    assert len(rows) == 200 and sql.endswith("LIMIT 200")


def test_long_query_is_interrupted(monkeypatch):
    monkeypatch.setattr(db.config, "QUERY_TIMEOUT_S", 0)
    with pytest.raises(OperationalError, match="interrupted"):
        db.run_query("WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r) SELECT COUNT(*) FROM r")


def test_demo_scope_matches_whole_table():
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", scope=DEMO) == [{"n": len(SALES)}]


def test_scope_filters_by_dataset():
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", scope=OTHER) == [{"n": 0}]


def test_scope_cte_prepended_to_llm_cte():
    sql = "WITH t AS (SELECT region, SUM(revenue) AS r FROM fact_sales GROUP BY region) SELECT COUNT(*) AS n FROM t"
    assert db.run_query(sql, scope=DEMO) == [{"n": 3}]
    rec = ("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 3) "
           "SELECT COUNT(*) AS n FROM c, (SELECT 1 FROM fact_sales LIMIT 1)")
    assert db.run_query(rec, scope=DEMO) == [{"n": 3}]


def test_scoped_columns_hide_extra_columns():
    rows = db.run_query("SELECT * FROM fact_sales LIMIT 1", scope=DEMO)
    assert tuple(rows[0]) == db.SCOPED_COLUMNS


def test_safe_query_returns_sql_without_scope_cte():
    sql, _ = db.safe_query("SELECT COUNT(*) FROM fact_sales", scope=DEMO)
    assert "current_sales" not in sql


def test_date_params_bind_on_sqlite():
    rows = db.run_query("SELECT COUNT(*) AS n FROM fact_sales WHERE txn_date BETWEEN :s AND :e",
                        {"s": date(2024, 1, 1), "e": date(2024, 12, 31)})
    assert rows[0]["n"] == (SALES.txn_date < "2025").sum()


def test_rows_are_json_plain():
    assert db._plain(Decimal("1.50")) == 1.5 and db._plain(date(2025, 1, 2)) == "2025-01-02" and db._plain("x") == "x"


def test_non_json_values_become_strings():  # e.g. Postgres interval from age(), uuid, bytea
    assert db._plain(timedelta(days=2)) == str(timedelta(days=2))
    assert db._plain(UUID(int=1)) == str(UUID(int=1))
    assert db._plain(True) is True and db._plain(None) is None and db._plain(3) == 3


def test_leading_comment_before_with_still_runs():
    sql = "-- ghi chú của LLM\nWITH t AS (SELECT region FROM fact_sales) SELECT COUNT(DISTINCT region) AS n FROM t"
    assert db.safe_query(sql, scope=DEMO)[1] == [{"n": 3}]


def test_llm_cannot_shadow_the_scope_view():
    sql = "WITH RECURSIVE current_sales(region) AS (SELECT 'EVIL') SELECT region FROM fact_sales"
    with pytest.raises(ValueError):
        db.safe_query(sql, scope=DEMO)
