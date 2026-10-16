import pytest
from sqlalchemy.exc import OperationalError

from app import db
from tests.conftest import SALES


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
