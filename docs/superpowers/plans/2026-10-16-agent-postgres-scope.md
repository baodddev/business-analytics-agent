# Agent: Postgres + tenant scope (A1–A9) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the agent run safely on ProfitBrain's multi-tenant Postgres: every query is limited to one tenant and one dataset. The SQLite demo keeps working.

**Architecture:**
- The backend sends `scope = {tenant_id, dataset_ids}` with every request.
- `app/db.py` prepends a `fact_sales` CTE over the `current_sales` view, filtered to the scope's dataset, so the LLM only ever sees that slice.
- On Postgres it also runs `SET LOCAL app.tenant_id` inside the transaction, so the backend's RLS applies.
- The guard rejects unknown functions (`set_config` …) and schema-qualified tables.
- The scope reaches the tools through LangGraph's `RunnableConfig`, not through globals.

**Tech Stack:** Python 3.14, FastAPI, LangGraph, SQLAlchemy 2, sqlglot 30, psycopg 3, pytest, Docker (postgres:17) for integration tests.

**Spec:** `D:\CodeProjects\ProfitBrain\docs\superpowers\specs\2026-10-16-agent-integration-design.md` (sections 4, 5, 10).

## Global Constraints

- `scope.tenant_id`: one UUID. `scope.dataset_ids`: a list of UUIDs with **exactly 1** element. Anything else is `400 INVALID_INPUT`.
- `scope` is **required** when `db.DIALECT == "postgres"` (`400 INVALID_INPUT`, message `"scope là bắt buộc"`). It is optional on SQLite.
- Tenant setting name: `app.tenant_id`. Set it with the `SET LOCAL` command, never with the `set_config()` function. The value is `str(UUID)`, which is safe to inline.
- Scope view name: `current_sales`, configurable via env `SCOPE_VIEW`. Its columns are `dataset_id` plus the 11 business columns `txn_date, product_code, product_name, category, region, channel, customer_segment, quantity, revenue, cost, discount`.
- Unchanged: `MAX_ROWS = 200`, `LLM_ROWS = 50`, the error envelope `{"error": {"code", "message"}}`, the SSE events `step/token/chart/done/error`.
- New dependency: `psycopg[binary]`, pinned to the exact version pip resolves (same style as `requirements.txt`). No other new runtime dependency.
- Postgres ≥ 15 (`security_invoker` views); integration tests use `postgres:17`.
- Work on branch `feat/postgres-scope`; one commit per task; commit messages in English conventional style and ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Postgres returns `Decimal` and `date` values.** Chart rows must still serialize in the SSE stream (`json.dumps` in `main.sse` has no `default=`), and the report must still return floats. → Task 2 `test_rows_are_json_plain`; Task 7 `test_chart_rows_serialize`.
2. **The LLM writes its own `WITH …` (including `WITH RECURSIVE`).** The scope CTE must be prepended, and the LLM's CTEs must still resolve. → Task 2 `test_scope_cte_prepended_to_llm_cte`.
3. **Scope points at a dataset of another tenant.** The result must be 0 rows, not a leak. → Task 7 `test_foreign_dataset_returns_nothing`.
4. **The demo user passes a `scope` on SQLite.** It must work rather than fail on a missing view, so `setup_db.py` creates a `current_sales` view with a fixed demo dataset id. → Task 2 `test_demo_scope_matches_whole_table`.
5. **A new dataset version is uploaded while `schema_text` is cached.** The prompt's category values must refresh within 10 minutes. → Task 3 `test_schema_cache_expires`.

---

### Task 1: Harden the SQL guard (A3)

**Files:**
- Modify: `app/sql_guard.py`
- Test: `tests/test_sql_guard.py`

**Interfaces:**
- Produces: `guard(sql, allowed, dialect, max_rows) -> str` keeps the same signature. It additionally raises `ValueError` for unknown functions and for schema-qualified tables. Add the module constant `SAFE_FUNCTIONS = {"julianday", "strftime", "age", "make_date", "date_part", "to_date", "now"}` (functions sqlglot parses as `exp.Anonymous` that are harmless).

- [ ] **Step 1: Create the branch** — `git switch -c feat/postgres-scope`

- [ ] **Step 2: Write the failing tests** (append to `tests/test_sql_guard.py`)

```python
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
```

- [ ] **Step 3: Run** `venv/Scripts/python.exe -m pytest tests/test_sql_guard.py -q` — Expected: the new reject cases FAIL (no `ValueError` raised).

- [ ] **Step 4: Implement in `guard`.**
  - After the table check, reject any `exp.Anonymous` whose lowercased `name` is not in `SAFE_FUNCTIONS`. Message: `"Không được dùng hàm: <name>."`
  - Reject any `exp.Table` with a non-empty `db` or `catalog`. Message: `"Không được ghi tên schema trước bảng."`

- [ ] **Step 5: Run** the full suite `venv/Scripts/python.exe -m pytest -q` — Expected: all pass.

- [ ] **Step 6: Commit** — `fix: reject unknown SQL functions and schema-qualified tables in guard`

---

### Task 2: Scoped query execution in `db.py` (A2, A5) + demo view

**Files:**
- Modify: `app/db.py`, `app/config.py`, `setup_db.py`
- Test: `tests/test_db.py`, `tests/test_dataset.py`

**Interfaces:**
- Produces in `app/db.py`:
  - `@dataclass(frozen=True) class Scope: tenant_id: UUID; dataset_ids: tuple[UUID, ...]`
  - `SCOPED_COLUMNS: tuple[str, ...]`: the 11 business columns, in the order listed in Global Constraints.
  - `scoped_sql(sql: str, scope: Scope) -> str`
  - `run_query(sql: str, params: dict | None = None, scope: Scope | None = None) -> list[dict]`
  - `safe_query(sql: str, scope: Scope | None = None, max_rows: int = config.MAX_ROWS) -> tuple[str, list[dict]]`. The returned SQL is the **guarded LLM SQL without the scope CTE**, because that is what users see under "Xem SQL".
- Produces in `app/config.py`: `SCOPE_VIEW = os.getenv("SCOPE_VIEW", "current_sales")`.
- Produces in `setup_db.py`: `DEMO_TENANT_ID = UUID("00000000-0000-4000-8000-000000000001")`, `DEMO_DATASET_ID = UUID("00000000-0000-4000-8000-0000000000d1")`. `build()` also creates the view `current_sales AS SELECT '<DEMO_DATASET_ID>' AS dataset_id, <11 columns> FROM fact_sales`, dropping it first if it exists.
- Produces in `tests/conftest.py`, after the `app` import, for all later tasks:
  - `DEMO = db.Scope(setup_db.DEMO_TENANT_ID, (setup_db.DEMO_DATASET_ID,))`: the whole demo table.
  - `OTHER = db.Scope(setup_db.DEMO_TENANT_ID, (UUID(int=7),))`: a dataset with no rows.

- [ ] **Step 1: Write the failing tests** (`tests/test_db.py`, importing `DEMO`, `OTHER`, `SALES` from `tests.conftest`)

```python
def test_demo_scope_matches_whole_table():
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", scope=DEMO) == [{"n": len(SALES)}]

def test_scope_filters_by_dataset():
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", scope=OTHER) == [{"n": 0}]

def test_scope_cte_prepended_to_llm_cte():
    sql = "WITH t AS (SELECT region, SUM(revenue) AS r FROM fact_sales GROUP BY region) SELECT COUNT(*) AS n FROM t"
    assert db.run_query(sql, scope=DEMO) == [{"n": 3}]
    rec = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 3) SELECT COUNT(*) AS n FROM c, (SELECT 1 FROM fact_sales LIMIT 1)"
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
```

Add to `tests/test_dataset.py`: `test_demo_view_exposes_scoped_columns`, which builds into a temp DB and asserts the `current_sales` columns are `["dataset_id", *db.SCOPED_COLUMNS]`.

- [ ] **Step 2: Run** `venv/Scripts/python.exe -m pytest tests/test_db.py tests/test_dataset.py -q` — Expected: FAIL (`Scope` / `scoped_sql` / `_plain` undefined; no view).

- [ ] **Step 3: Implement.**
  - `scoped_sql`: parse with sqlglot in `DIALECT`. Build the CTE `fact_sales AS (SELECT <SCOPED_COLUMNS> FROM <SCOPE_VIEW> WHERE dataset_id IN ('<uuid>', …))`. **Insert it as the first CTE**: insert at position 0 of the existing `with` expressions, or create a new `With`. Keep the `recursive` flag of an existing `WITH`.
  - `run_query`:
    - When `scope` is set, rewrite the SQL with `scoped_sql`.
    - On Postgres with a scope, first execute `SET LOCAL app.tenant_id = '<uuid>'` on the same connection.
    - Bind `date` values with `bindparam(name, type_=Date)`. SQLAlchemy turns them into ISO text on SQLite and `date` on Postgres.
    - Map every value through `_plain`: `Decimal` → `float`, `date`/`datetime` → `isoformat()`, everything else unchanged.
  - `safe_query`: `guard` first, then `run_query(guarded, scope=scope)`; return `(guarded, rows)`.
  - `setup_db.build`: create the view after `to_sql`.

- [ ] **Step 4: Run** `venv/Scripts/python.exe setup_db.py` then `venv/Scripts/python.exe -m pytest -q` — Expected: all pass.

- [ ] **Step 5: Commit** — `feat: run queries inside a dataset scope CTE and tenant setting`

---

### Task 3: Thread scope through tools, agent and report (A1, A4)

**Files:**
- Modify: `app/tools.py`, `app/agent.py`, `app/report.py`
- Test: `tests/test_agent.py`, `tests/test_report.py`

**Interfaces:**
- Consumes: `db.Scope`, `db.safe_query(sql, scope=…)`, `db.run_query(sql, params, scope=…)`, `db.SCOPED_COLUMNS` (Task 2).
- Produces:
  - Tools: `run_sql(query: str, config: RunnableConfig)` and `make_chart(type, title, x, y, query, config: RunnableConfig)`. LangChain injects `config` and keeps it out of the tool schema. Read the scope with `config.get("configurable", {}).get("scope")`.
  - `agent.stream_chat(message: str, history: list[dict], scope: db.Scope | None = None)` passes `{"configurable": {"scope": scope}}` together with `recursion_limit`.
  - `agent.schema_text(scope: db.Scope | None = None) -> str`.
  - `report.build_report(start: date, end: date, region: str | None, scope: db.Scope | None = None)`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_agent.py
def test_tools_use_scope_from_config(monkeypatch):
    seen = []
    class Recording(FakeLLM):
        def _generate(self, messages, *a, **k):
            seen.append(messages)
            return super()._generate(messages, *a, **k)
    script = iter([call("run_sql", 1, query="SELECT COUNT(*) AS n FROM fact_sales"), AIMessage("ok")])
    monkeypatch.setattr(config, "get_llm", lambda: Recording(messages=script, disable_streaming=True))
    list(agent.stream_chat("x", [], scope=OTHER))                # OTHER: dataset with no rows
    assert seen[1][-1].content == '[{"n": 0}]'

def test_schema_text_describes_scope_only():
    text = agent.schema_text(OTHER)
    assert "tenant_id" not in text and "Giá trị của region" not in text   # no rows -> no category values
    assert "Miền Bắc" in agent.schema_text(DEMO)

def test_schema_cache_expires(monkeypatch):
    first = agent.schema_text(DEMO)
    monkeypatch.setattr(agent.time, "time", lambda: 10**10)          # far-future 10-minute bucket
    monkeypatch.setattr(agent.db, "safe_query", lambda *a, **k: ("", []))
    assert agent.schema_text(DEMO) != first
```

```python
# tests/test_report.py
def test_report_respects_scope(fake_llm):
    fake_llm([])
    rep = build_report(date(2024, 1, 1), date(2025, 12, 31), None, scope=OTHER)
    assert rep["kpis"]["orders"] == 0 and rep["sections"] == []
```

- [ ] **Step 2: Run** `venv/Scripts/python.exe -m pytest tests/test_agent.py tests/test_report.py -q` — Expected: FAIL (`stream_chat` / `build_report` reject `scope`).

- [ ] **Step 3: Implement.**
  - Tools: read the scope from `config`.
  - `schema_text`:
    - Column list: `db.SCOPED_COLUMNS`, with the type taken from the first sample row's Python value (`str`, `int`, `float`). Do not use `inspect()` any more.
    - Sample rows and `SELECT DISTINCT` category values go through `safe_query(..., scope=scope)`.
    - The table name in the text stays `fact_sales`.
    - Cache: an inner `functools.lru_cache(maxsize=128)` function keyed by `(scope, int(time.time() // 600))`. Use `import time` at module level so the test can patch `agent.time.time`.
  - `build_report`:
    - Pass `scope` to every `run_query`.
    - Pass `start`/`end` as `date` objects, not `isoformat()` strings.
    - `period` still shows ISO strings.

- [ ] **Step 4: Run** `venv/Scripts/python.exe -m pytest -q` — Expected: all pass. Existing tests call without `scope` and must stay green.

- [ ] **Step 5: Commit** — `feat: pass request scope to tools, schema prompt and report`

---

### Task 4: `scope` in the HTTP API (A1)

**Files:**
- Modify: `app/main.py`, `README.md` (API table + "Dùng DB của backend" bullet)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `agent.stream_chat(..., scope)`, `report.build_report(..., scope)` (Task 3), `db.DIALECT`.
- Produces:
  - `class ScopeIn(BaseModel)`: `tenant_id: UUID`, `dataset_ids: list[UUID] = Field(min_length=1, max_length=1)`, `def to_scope(self) -> db.Scope`.
  - `ChatRequest.scope: ScopeIn | None = None`, `ReportRequest.scope: ScopeIn | None = None`.
  - A helper `_scope(s: ScopeIn | None) -> db.Scope | None` raises `ApiError(400, "INVALID_INPUT", "scope là bắt buộc")` when `db.DIALECT == "postgres"` and `s is None`.

- [ ] **Step 1: Write the failing tests**

```python
SCOPE = {"tenant_id": str(setup_db.DEMO_TENANT_ID), "dataset_ids": [str(setup_db.DEMO_DATASET_ID)]}

@pytest.mark.parametrize("scope", [
    {"tenant_id": "not-a-uuid", "dataset_ids": [SCOPE["dataset_ids"][0]]},
    {"tenant_id": SCOPE["tenant_id"], "dataset_ids": []},
    {"tenant_id": SCOPE["tenant_id"], "dataset_ids": [SCOPE["dataset_ids"][0]] * 2},
])
def test_invalid_scope(scope):
    r = client.post("/chat", json={"message": "hi", "scope": scope}, headers=KEY)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_INPUT"

def test_scope_required_on_postgres(monkeypatch):
    monkeypatch.setattr(db, "DIALECT", "postgres")
    for path, body in [("/chat", {"message": "hi"}), ("/report", {"from": "2025-01-01", "to": "2025-01-31"})]:
        r = client.post(path, json=body, headers=KEY)
        assert r.status_code == 400 and r.json()["error"]["message"] == "scope là bắt buộc"

def test_chat_with_scope(fake_llm):
    fake_llm(script())
    r = client.post("/chat", json={"message": "Khu vực nào doanh thu cao nhất?", "scope": SCOPE}, headers=KEY)
    assert r.status_code == 200 and len(r.json()["charts"][0]["data"]) == 3

def test_report_with_scope(fake_llm):
    fake_llm([AIMessage("## Nhận xét\n- ...")])
    r = client.post("/report", json={"from": "2025-01-01", "to": "2025-03-31", "scope": SCOPE}, headers=KEY)
    assert r.status_code == 200 and r.json()["kpis"]["orders"] > 0
```

- [ ] **Step 2: Run** `venv/Scripts/python.exe -m pytest tests/test_api.py -q` — Expected: FAIL (scope ignored / no 400).

- [ ] **Step 3: Implement the models and `_scope`, and use them in `/chat`, `/chat/stream`, `/report`.** Call `_scope` before streaming starts, so `/chat/stream` returns a plain 400 rather than an SSE `error`. In the README, document `scope` in the API table and give the demo ids.

- [ ] **Step 4: Run** `venv/Scripts/python.exe -m pytest -q` — Expected: all pass.

- [ ] **Step 5: Commit** — `feat: accept tenant/dataset scope in chat and report API`

---

### Task 5: Fake LLM provider (A9)

**Files:**
- Create: `app/fake_llm.py`
- Modify: `app/config.py`, `.env.example`, `README.md` (one line under "Cấu hình")
- Test: `tests/test_fake_llm.py`

**Interfaces:**
- Produces:
  - `class ScriptedLLM(BaseChatModel)` with `bind_tools(tools, **kw)`, which returns a copy whose `has_tools=True`.
  - The constant `FAKE_SQL = "SELECT COUNT(*) AS orders, SUM(revenue) AS revenue FROM fact_sales"`.
  - `config.get_llm()` returns `ScriptedLLM()` when env `LLM_PROVIDER == "fake"`. Read the env var **at call time**, like `OPENAI_BASE_URL` already is, so `monkeypatch.setenv` works. In that mode `OPENAI_*` are not required.
- Behaviour, decided by the last message:
  - **No tools bound** (the report): return the text `"## Nhận xét\n- Câu trả lời từ LLM giả.\n## Đề xuất\n- Câu trả lời từ LLM giả."`.
  - **Last message is a `ToolMessage`:** return `"Theo dữ liệu: " + content[:500]`.
  - **Otherwise:** one `run_sql` tool call with `FAKE_SQL`.
  - Every response carries `usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}`.

- [ ] **Step 1: Write the failing tests**

```python
def test_chat_runs_end_to_end_with_fake_llm(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    *_, (_, done) = agent.stream_chat("Tổng quan?", [], scope=DEMO)
    assert done["sql"] and done["answer"].startswith("Theo dữ liệu:") and str(len(SALES)) in done["answer"]
    assert done["usage"]["input_tokens"] == 200      # two LLM calls

def test_report_with_fake_llm(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    rep = report.build_report(date(2025, 1, 1), date(2025, 12, 31), None, scope=DEMO)
    assert rep["summary"].startswith("## Nhận xét")
```

- [ ] **Step 2: Run** `venv/Scripts/python.exe -m pytest tests/test_fake_llm.py -q` — Expected: FAIL (`LLM_PROVIDER` ignored, tries a real provider).

- [ ] **Step 3: Implement `ScriptedLLM._generate` and the switch in `get_llm`.** The test needs `stream_chat`'s `messages` stream mode, and `BaseChatModel` falls back to `_generate` there, so implementing `_stream` is not needed.

- [ ] **Step 4: Run** `venv/Scripts/python.exe -m pytest -q` — Expected: all pass.

- [ ] **Step 5: Commit** — `feat: add LLM_PROVIDER=fake for integration and load tests`

---

### Task 6: Verify cancellation stops further LLM calls (A6)

**Files:**
- Test: `tests/test_agent.py`
- Modify (only if the test fails): `app/agent.py`

**Interfaces:**
- Consumes: `agent.stream_chat` (Task 3).

- [ ] **Step 1: Write the test**

```python
def test_closing_stream_stops_llm_calls(monkeypatch):
    calls = []
    class Counting(FakeLLM):
        def _generate(self, *a, **k):
            calls.append(1)
            return super()._generate(*a, **k)
    script = iter([call("run_sql", i, query="SELECT 1 FROM fact_sales") for i in range(10)])
    monkeypatch.setattr(config, "get_llm", lambda: Counting(messages=script, disable_streaming=True))
    gen = agent.stream_chat("x", [])
    next(e for e in gen if e[0] == "step")
    gen.close()
    assert len(calls) == 1
```

- [ ] **Step 2: Run** `venv/Scripts/python.exe -m pytest tests/test_agent.py::test_closing_stream_stops_llm_calls -q` — Expected: PASS. If it fails, close the graph stream explicitly in a `finally:` in `stream_chat`.

- [ ] **Step 3: Note the caveat in the README** under API: *"Ngắt kết nối SSE thì agent không gọi LLM thêm lượt nào; lượt đang chạy dở vẫn chạy cho xong."*

- [ ] **Step 4: Commit** — `test: pin that closing the chat stream stops LLM calls`

---

### Task 7: Postgres integration tests (A8)

**Files:**
- Create: `tests_pg/docker-compose.yml`, `tests_pg/init.sql`, `tests_pg/conftest.py`, `tests_pg/test_postgres.py`, `pytest.ini`
- Modify: `requirements.txt` (add `psycopg[binary]==<resolved>`), `README.md` (new subsection "Chạy với Postgres", with the `DATABASE_URL=postgresql+psycopg://…` format and the test command)

**Interfaces:**
- Consumes: everything above. `LLM_PROVIDER=fake` (Task 5).
- Produces: `pytest.ini` containing `[pytest]\ntestpaths = tests`, so a plain `pytest` keeps running only the SQLite suite. Run Postgres tests with `pytest tests_pg`.

**Fixtures:**
- `docker-compose.yml`: `postgres:17`, host port `55432`, `POSTGRES_PASSWORD=postgres`, `POSTGRES_DB=agent_test`, with `init.sql` mounted into `/docker-entrypoint-initdb.d/`.
- `init.sql` mirrors the backend:
  - `datasets(id uuid pk, tenant_id uuid, current_version_id uuid, deleted_at timestamptz)`.
  - `fact_sales(id bigserial, tenant_id uuid, dataset_version_id uuid, <11 columns with backend types: txn_date date, text columns varchar, quantity numeric(18,4), revenue/cost/discount numeric(18,2)>, extra jsonb)`.
  - The RLS block from `ProfitBrain.Infrastructure/Persistence/RowLevelSecurity.cs` (`ENABLE` + `FORCE` + the `tenant_isolation` policy with predicate `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`) on both tables.
  - The `current_sales` view and the role/grant/`REVOKE set_config` block from spec §4.1, using role names `profitbrain_app` / `profitbrain_agent` and agent password `agent`.
- `conftest.py`:
  - **Seed as the superuser** (which bypasses RLS):
    - Tenant A, dataset A: rows `setup_db.generate()[:3000]` as the current version, plus 500 more rows under an **old** version id.
    - Tenant B, dataset B: 1000 rows with `region` replaced by `"Hà Nội"`.
  - Then set `DATABASE_URL=postgresql+psycopg://profitbrain_agent:agent@localhost:55432/agent_test`, `ALLOWED_TABLES=fact_sales`, `LLM_PROVIDER=fake`, `AGENT_API_KEY=test-key` **before importing `app`**.
  - Skip the whole module with a clear reason if port 55432 is unreachable.

- [ ] **Step 1: Write the tests** (`tests_pg/test_postgres.py`)

```python
def test_scope_sees_only_current_version_of_own_dataset():
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", scope=A) == [{"n": 3000}]

def test_foreign_dataset_returns_nothing():           # tenant A asking for B's dataset
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", scope=db.Scope(A.tenant_id, B.dataset_ids)) == [{"n": 0}]

def test_unscoped_agent_role_sees_nothing():          # no SET LOCAL -> RLS hides every row
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales") == [{"n": 0}]

def test_agent_role_cannot_call_set_config():
    with pytest.raises(sqlalchemy.exc.ProgrammingError, match="permission denied"):
        db.run_query("SELECT set_config('app.tenant_id', :t, false)", {"t": str(B.tenant_id)}, scope=A)

def test_agent_role_is_read_only():
    with pytest.raises(sqlalchemy.exc.DBAPIError, match="read-only|permission denied"):
        db.run_query("INSERT INTO datasets(id, tenant_id) VALUES (gen_random_uuid(), gen_random_uuid())")

def test_schema_text_per_tenant():
    assert "Hà Nội" in agent.schema_text(B) and "Hà Nội" not in agent.schema_text(A)

def test_report_kpis_match_pandas():
    rep = report.build_report(date(2024, 1, 1), date(2024, 3, 31), None, scope=A)
    d = SEED_A[(SEED_A.txn_date >= "2024-01-01") & (SEED_A.txn_date <= "2024-03-31")]
    assert rep["kpis"]["orders"] == len(d) and rep["kpis"]["revenue"] == pytest.approx(d.revenue.sum(), abs=0.01)

def test_chart_rows_serialize():
    r = client.post("/chat/stream", json={"message": "x", "scope": SCOPE_A}, headers=KEY)
    assert sse_events(r.text)[-1][0] == "done"        # json.dumps succeeded on Decimal/date rows

def test_postgres_requires_scope():
    r = client.post("/chat", json={"message": "x"}, headers=KEY)
    assert r.status_code == 400
```

(`sse_events` is the helper in `tests/test_api.py`; import it from there.)

- [ ] **Step 2: Start Postgres** — `docker compose -f tests_pg/docker-compose.yml up -d --wait`

- [ ] **Step 3: Run** `venv/Scripts/python.exe -m pytest tests_pg -q` — Expected: PASS. If anything fails, fix the code from the earlier tasks, not the test. Expected trouble spots: `SET LOCAL` placement, `Date` binding, `_plain`.

- [ ] **Step 4: Run** `venv/Scripts/python.exe -m pytest -q` — Expected: the SQLite suite still passes and the `tests_pg` suite is not collected.

- [ ] **Step 5: Stop Postgres and commit** — `docker compose -f tests_pg/docker-compose.yml down -v`; commit `test: Postgres integration tests for scope, RLS and read-only role`

---

### Task 8: Trace id in logs (A7)

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Produces: an HTTP middleware that logs one line per request: `request method=… path=… status=… ms=… trace=<traceparent header, else X-Request-Id, else "-">`. No API change.

- [ ] **Step 1: Write the failing test**

```python
def test_request_log_has_trace_id(caplog):
    with caplog.at_level("INFO"):
        client.get("/health", headers={"traceparent": "00-abc-def-01"})
    assert any("trace=00-abc-def-01" in m and "path=/health" in m for m in caplog.messages)
```

- [ ] **Step 2: Run** `venv/Scripts/python.exe -m pytest tests/test_api.py::test_request_log_has_trace_id -q` — Expected: FAIL.

- [ ] **Step 3: Implement** with `@app.middleware("http")`. For streaming responses, `ms` measures until the headers are sent; that is acceptable, and the `chat …` log line from `stream_chat` has the full latency.

- [ ] **Step 4: Run** `venv/Scripts/python.exe -m pytest -q` — Expected: all pass.

- [ ] **Step 5: Commit** — `feat: log a trace id per request`
