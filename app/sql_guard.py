import sqlglot
from sqlglot import exp

# Functions sqlglot doesn't model (parsed as Anonymous) that are still harmless. Every other unknown function is
# rejected: that blocks set_config/current_setting (tenant switching under RLS), pg_read_file, pg_sleep, dblink...
SAFE_FUNCTIONS = {"julianday", "strftime", "age", "make_date", "date_part", "to_date", "now"}


def guard(sql: str, allowed: set[str], dialect: str, max_rows: int, reserved: set[str] = frozenset()) -> str:
    """Return a safe, row-limited version of `sql`, or raise ValueError explaining why it is rejected."""
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except sqlglot.errors.SqlglotError as e:
        raise ValueError(f"SQL không hợp lệ: {e}") from None
    if len(statements) != 1:
        raise ValueError("Chỉ được chạy đúng 1 câu lệnh.")
    query = statements[0]
    if not isinstance(query, exp.Query) or query.find(exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop):
        raise ValueError("Chỉ cho phép câu lệnh SELECT.")

    ctes = {cte.alias_or_name.lower() for cte in query.find_all(exp.CTE)}
    # A CTE named like a real table/view would shadow it: inside WITH RECURSIVE even the prepended scope CTE
    # would read the LLM's rows instead of current_sales.
    if shadowed := ctes & (allowed | reserved):
        raise ValueError(f"Không được đặt tên CTE trùng tên bảng: {', '.join(sorted(shadowed))}.")
    tables = {t.name.lower() for t in query.find_all(exp.Table)} - ctes
    denied = tables - allowed
    if denied:
        raise ValueError(f"Không được truy cập bảng: {', '.join(sorted(denied)) or '(table function)'}. Chỉ cho phép: {', '.join(sorted(allowed))}.")
    if any(t.args.get("db") or t.args.get("catalog") for t in query.find_all(exp.Table)):
        raise ValueError("Không được ghi tên schema trước bảng.")
    for f in query.find_all(exp.Anonymous):
        if f.name.lower() not in SAFE_FUNCTIONS:
            raise ValueError(f"Không được dùng hàm: {f.name}.")

    limit = query.args.get("limit")
    n = limit.expression if limit else None
    if not (isinstance(n, exp.Literal) and n.is_int and int(n.this) <= max_rows):
        query = query.limit(max_rows)
    # comments=False: a leading comment would land between the prepended scope CTE and the query's own WITH.
    return query.sql(dialect=dialect, comments=False)
