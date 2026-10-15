import pytest

from app.sql_guard import guard

ALLOWED = {"sales"}


def g(sql, dialect="sqlite"):
    return guard(sql, ALLOWED, dialect, 200)


def test_adds_limit_to_plain_select():
    assert g("SELECT Branch FROM sales").endswith("LIMIT 200")


def test_allows_cte_on_allowed_table():
    assert g("WITH t AS (SELECT * FROM sales) SELECT * FROM t").startswith("WITH t AS")


def test_caps_large_limit_and_keeps_small_one():
    assert g("SELECT * FROM sales LIMIT 1000").endswith("LIMIT 200")
    assert g("SELECT * FROM sales LIMIT 5").endswith("LIMIT 5")


def test_uses_target_dialect_for_limit():
    assert g("SELECT * FROM sales", "tsql") == "SELECT TOP 200 * FROM sales"


@pytest.mark.parametrize("sql", [
    "DROP TABLE sales",
    "INSERT INTO sales (Branch) VALUES ('x')",
    "UPDATE sales SET Sales = 0",
    "DELETE FROM sales",
    "SELECT 1; DROP TABLE sales",
    "SELECT * FROM sales /* hidden */; DELETE FROM sales",
    "PRAGMA table_info(sales)",
    "ATTACH DATABASE 'x.db' AS x",
    "SELECT * FROM sqlite_master",
    "SELECT * FROM pragma_table_info('sales')",
    "SELECT * FROM users",
    "SELECT * FROM (SELECT * FROM users) u",
    "not sql at all",
    "",
])
def test_rejects_unsafe_sql(sql):
    with pytest.raises(ValueError):
        g(sql)
