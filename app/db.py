import httpx

from app import config
from app.sql_guard import guard

# The agent holds no database credentials: every query goes to the backend, which reads the data token, applies
# tenant (RLS) + dataset scope and runs it as a read-only role. See docs/superpowers/specs/2026-10-19-backend-data-gateway-design.md.
DIALECT = config.SQL_DIALECT
# The business columns the backend's scoped `fact_sales` exposes; tenant_id, dataset_version_id and extra stay hidden.
SCOPED_COLUMNS = ("txn_date", "product_code", "product_name", "category", "region", "channel", "customer_segment",
                  "quantity", "revenue", "cost", "discount")
# The backend's view behind `fact_sales`; an LLM CTE with this name could shadow it inside the backend's scope CTE.
SCOPE_VIEW = "current_sales"

_client = httpx.Client(base_url=config.BACKEND_URL, timeout=config.QUERY_TIMEOUT_S + 5)


class BackendError(Exception):
    """The backend could not run the query (down, key or data token rejected, 5xx): nothing the LLM can fix."""


def run_query(sql: str, token: str, params: dict[str, str] | None = None) -> list[dict]:
    """Run `sql` through the backend in the scope that `token` (signed by the backend) grants."""
    return query(sql, token, params)["rows"]


def query(sql: str, token: str, params: dict[str, str] | None = None) -> dict:
    """Like run_query, but return the whole response: {"rows", "scope"}. `scope` is the backend's verified id of the
    data the token reads, so the agent can cache per dataset without reading the token itself."""
    try:
        r = _client.post("/internal/agent/query", json={"sql": sql, "params": params or {}},
                         headers={"X-API-Key": config.BACKEND_API_KEY, "X-Data-Token": token})
    except httpx.HTTPError as e:
        raise BackendError(f"Không gọi được backend: {e}") from None
    if r.status_code == 400:  # SQL rejected or failed in the DB: the LLM reads the message and fixes its query
        raise ValueError(r.json()["error"]["message"])
    if r.status_code != 200:
        raise BackendError(f"Backend trả về {r.status_code}: {r.text[:200]}")
    return r.json()


def safe_query(sql: str, token: str, max_rows: int = config.MAX_ROWS) -> tuple[str, list[dict]]:
    """Guard an untrusted (LLM-written) query, run it through the backend, and return (guarded_sql, rows)."""
    safe = guard(sql, config.ALLOWED_TABLES, DIALECT, max_rows, reserved={SCOPE_VIEW})
    return safe, run_query(safe, token)
