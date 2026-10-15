import time

from sqlalchemy import create_engine, text

from app import config
from app.sql_guard import guard

_url = config.DATABASE_URL
if _url.startswith("sqlite:///") and "mode=ro" not in _url:
    # Second line of defence behind sql_guard: the connection itself cannot write.
    _url = f"sqlite:///file:{_url.removeprefix('sqlite:///')}?mode=ro&uri=true"
engine = create_engine(_url)
DIALECT = {"postgresql": "postgres", "mssql": "tsql"}.get(engine.dialect.name, engine.dialect.name)

# shortcut: the query timeout is enforced only for SQLite; on Postgres/SQL Server set it on the read-only DB user.


def run_query(sql: str, params: dict | None = None) -> list[dict]:
    with engine.connect() as conn:
        if engine.dialect.name == "sqlite":
            # Abort a statement running past QUERY_TIMEOUT_S (raises OperationalError: interrupted).
            deadline = time.monotonic() + config.QUERY_TIMEOUT_S
            conn.connection.driver_connection.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
        return [dict(row) for row in conn.execute(text(sql), params or {}).mappings()]


def safe_query(sql: str, max_rows: int = config.MAX_ROWS) -> tuple[str, list[dict]]:
    """Guard an untrusted (LLM-written) query, run it, and return (executed_sql, rows)."""
    safe = guard(sql, config.ALLOWED_TABLES, DIALECT, max_rows)
    return safe, run_query(safe)
