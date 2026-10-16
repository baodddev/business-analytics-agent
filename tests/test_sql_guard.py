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


@pytest.mark.parametrize("sql", [
    "SELECT set_config('app.tenant_id', 'x', false) FROM sales",
    "SELECT * FROM sales WHERE set_config('app.tenant_id', 'x', false) IS NOT NULL",
    "SELECT current_setting('app.tenant_id') FROM sales",
    "SELECT pg_read_file('/etc/passwd') FROM sales",
    "SELECT pg_sleep(10) FROM sales",
    "SELECT * FROM public.sales",
    "SELECT * FROM main.sales",
])
@pytest.mark.parametrize("dialect", ["sqlite", "postgres"])
def test_rejects_unsafe_functions_and_qualified_tables(sql, dialect):
    with pytest.raises(ValueError):
        g(sql, dialect)


@pytest.mark.parametrize("sql,dialect", [
    ("SELECT to_char(d, 'YYYY-MM'), date_trunc('month', d), EXTRACT(MONTH FROM d) FROM sales", "postgres"),
    ("SELECT age(d), make_date(2025, 1, 1) FROM sales", "postgres"),
    ("SELECT strftime('%Y-%m', d), julianday(d), substr(d, 1, 7) FROM sales", "sqlite"),
    ("SELECT ROUND(100.0 * SUM(x) / SUM(y), 2), COALESCE(a, 0), RANK() OVER (ORDER BY x) FROM sales", "postgres"),
])
def test_allows_common_analytics_functions(sql, dialect):
    g(sql, dialect)


@pytest.mark.parametrize("sql", [
    "WITH sales AS (SELECT 1 AS x) SELECT * FROM sales",
    "WITH RECURSIVE current_sales(x) AS (SELECT 1) SELECT * FROM sales",
])
def test_rejects_cte_named_like_a_real_table(sql):
    with pytest.raises(ValueError):
        guard(sql, ALLOWED, "postgres", 200, reserved={"current_sales"})
