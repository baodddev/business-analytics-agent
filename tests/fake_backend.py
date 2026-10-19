"""In-process stand-in for the backend's agent query endpoint, over the SQLite demo DB, for tests and evals.

Follows docs/superpowers/specs/2026-10-19-backend-data-gateway-design.md, minus what SQLite lacks (RLS, a DB role,
statement_timeout). Tokens are fixed strings here; the real backend signs and checks them.
"""
import json
import re
import sqlite3
from pathlib import Path
from uuid import UUID

import httpx

import setup_db
from app import db

API_KEY = "backend-key"
DEMO_TOKEN = "demo-token"  # the whole demo table
EMPTY_TOKEN = "empty-token"  # a dataset with no rows
TOKENS = {DEMO_TOKEN: setup_db.DEMO_DATASET_ID, EMPTY_TOKEN: UUID(int=7)}
MAX_ROWS = 5000
_WITH = re.compile(r"^\s*WITH(\s+RECURSIVE)?\s+", re.IGNORECASE)


def scoped_sql(sql: str, dataset_id: UUID) -> str:
    """Prepend a `fact_sales` CTE so the query only sees the token's dataset (spec §5, step 4)."""
    cte = f"fact_sales AS (SELECT {', '.join(db.SCOPED_COLUMNS)} FROM {db.SCOPE_VIEW} WHERE dataset_id = '{dataset_id}')"
    m = _WITH.match(sql)
    if m:  # the scope CTE goes first so the query's own CTEs can read it
        return f"WITH{m.group(1) or ''} {cte}, {sql[m.end():]}"
    return f"WITH {cte} {sql}"


def client(db_path: Path) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        dataset_id = TOKENS.get(request.headers.get("x-data-token", ""))
        if request.headers.get("x-api-key") != API_KEY or dataset_id is None:
            return httpx.Response(401, json={"error": {"code": "UNAUTHORIZED", "message": "Sai key hoặc data token."}})
        body = json.loads(request.content)
        try:
            with sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True) as conn:
                conn.row_factory = sqlite3.Row
                rows = [dict(r) for r in conn.execute(scoped_sql(body["sql"], dataset_id), body["params"]).fetchmany(MAX_ROWS)]
        except sqlite3.Error as e:
            return httpx.Response(400, json={"error": {"code": "SQL_ERROR", "message": str(e)}})
        return httpx.Response(200, json={"rows": rows, "scope": str(dataset_id)})

    return httpx.Client(base_url="http://backend", transport=httpx.MockTransport(handle))
