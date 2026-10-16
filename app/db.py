import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Date, bindparam, create_engine, text

from app import config
from app.sql_guard import guard

_url = config.DATABASE_URL
if _url.startswith("sqlite:///") and "mode=ro" not in _url:
    # Second line of defence behind sql_guard: the connection itself cannot write.
    _url = f"sqlite:///file:{_url.removeprefix('sqlite:///')}?mode=ro&uri=true"
engine = create_engine(_url)
DIALECT = {"postgresql": "postgres", "mssql": "tsql"}.get(engine.dialect.name, engine.dialect.name)

# shortcut: the query timeout is enforced only for SQLite; on Postgres/SQL Server set it on the read-only DB user.

# The business columns the LLM may see; tenant_id, dataset_version_id and extra stay hidden behind the scope CTE.
SCOPED_COLUMNS = ("txn_date", "product_code", "product_name", "category", "region", "channel", "customer_segment",
                  "quantity", "revenue", "cost", "discount")
_WITH = re.compile(r"^\s*WITH(\s+RECURSIVE)?\s+", re.IGNORECASE)


@dataclass(frozen=True)
class Scope:
    """The tenant and dataset(s) one request may read, as decided by the backend."""
    tenant_id: UUID
    dataset_ids: tuple[UUID, ...]


def scoped_sql(sql: str, scope: Scope) -> str:
    """Prepend a `fact_sales` CTE so the query only sees the scope's datasets."""
    # Text, not sqlglot: sqlglot rewrites :name params to %(name)s for Postgres, which breaks text() binding.
    # Safe because `sql` is guard-normalised LLM SQL or fixed report SQL, and the ids are UUID objects.
    ids = ", ".join(f"'{d}'" for d in scope.dataset_ids)
    cte = f"fact_sales AS (SELECT {', '.join(SCOPED_COLUMNS)} FROM {config.SCOPE_VIEW} WHERE dataset_id IN ({ids}))"
    m = _WITH.match(sql)
    if m:  # the scope CTE goes first so the query's own CTEs can read it
        return f"WITH{m.group(1) or ''} {cte}, {sql[m.end():]}"
    return f"WITH {cte} {sql}"


def _plain(v):
    # Postgres returns Decimal/date; keep rows JSON-serialisable for the SSE stream and the LLM.
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    # Anything else JSON can't hold (interval from age(), uuid, bytea...) would crash the SSE json.dumps.
    return v if v is None or isinstance(v, (str, int, float, bool, list, dict)) else str(v)


def run_query(sql: str, params: dict | None = None, scope: Scope | None = None) -> list[dict]:
    params = params or {}
    if scope:
        sql = scoped_sql(sql, scope)
    # Date type: ISO text on SQLite, a real date on Postgres (comparing a date column with varchar fails there).
    stmt = text(sql).bindparams(*[bindparam(k, type_=Date) for k, v in params.items() if isinstance(v, date)])
    with engine.connect() as conn:
        if engine.dialect.name == "sqlite":
            # Abort a statement running past QUERY_TIMEOUT_S (raises OperationalError: interrupted).
            deadline = time.monotonic() + config.QUERY_TIMEOUT_S
            conn.connection.driver_connection.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
        elif scope:
            # RLS reads this setting. SET LOCAL ends with the transaction, so pooled connections stay clean;
            # the value is a UUID object, so inlining it is safe (SET takes no bind parameters).
            conn.execute(text(f"SET LOCAL app.tenant_id = '{scope.tenant_id}'"))
        return [{k: _plain(v) for k, v in row.items()} for row in conn.execute(stmt, params).mappings()]


def safe_query(sql: str, scope: Scope | None = None, max_rows: int = config.MAX_ROWS) -> tuple[str, list[dict]]:
    """Guard an untrusted (LLM-written) query, run it in `scope`, and return (guarded_sql, rows)."""
    safe = guard(sql, config.ALLOWED_TABLES, DIALECT, max_rows, reserved={config.SCOPE_VIEW.lower()})
    return safe, run_query(safe, scope=scope)
