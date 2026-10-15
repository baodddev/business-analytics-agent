# Business Analytics Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Service FastAPI chạy AI Agent (LangGraph) trả lời câu hỏi kinh doanh bằng SQL read-only, trả chart spec, và sinh báo cáo KPI.

**Architecture:** FastAPI (`app/main.py`) → LangGraph graph (`app/agent.py`) với 2 tool (`run_sql`, `make_chart`) → `db.safe_query` (sqlglot guard + engine read-only). Báo cáo (`app/report.py`) chạy truy vấn KPI cố định, LLM chỉ viết nhận xét. Agent stateless.

**Tech Stack:** Python 3.14, FastAPI 0.143, LangGraph 1.2, langchain-openai 1.7, SQLAlchemy 2.0, sqlglot 30, pandas 3.0, pytest 9.

**Spec:** `docs/superpowers/specs/2026-10-15-business-analytics-agent-design.md`

**Ghi chú thực thi:** người dùng tự commit; mỗi task kết thúc bằng commit message đề xuất thay cho lệnh `git commit`. Code đầy đủ nằm trong các file được tạo ở từng task; plan ghi interface và danh sách test để kiểm.

## Global Constraints

- Chỉ `SELECT` (cho phép CTE), đúng 1 statement, bảng ∈ `ALLOWED_TABLES` (mặc định `sales`), tối đa 200 dòng.
- SQLite mở `mode=ro`; timeout truy vấn 10 giây.
- Tối đa 8 bước tool; `ChatOpenAI(timeout=60, max_retries=2)`.
- `history`: chỉ dùng 10 lượt (20 message) gần nhất; `message` 1–2000 ký tự.
- Lỗi: `{"error": {"code", "message"}}` — 400 `INVALID_INPUT`, 401 `UNAUTHORIZED`, 502 `LLM_ERROR`, 503 `DB_ERROR`.
- `AGENT_API_KEY` rỗng ⇒ mọi request bị từ chối (fail closed).
- Test không gọi LLM thật.

## Review Focus

- DB không truy cập được khi gọi `/report` / `/health` → 503 `DB_ERROR`, không 500.
- LLM gọi `make_chart` với `x`/`y` không có trong kết quả → lỗi trả về cho LLM, không crash.
- Truy vấn trả > 200 dòng (`SELECT * FROM sales`) → bị cắt còn 200.
- LLM lặp tool vô hạn → dừng ở 8 bước, trả câu xin lỗi, HTTP 200.
- Tiếng Việt trong SSE/JSON → giữ nguyên Unicode (`ensure_ascii=False`).

---

### Task 1: Dependencies + config

**Files:** Modify `requirements.txt`, `.env.example`; Create `app/__init__.py`, `app/config.py`

**Produces:** `config.DATABASE_URL: str`, `config.ALLOWED_TABLES: set[str]`, `config.AGENT_API_KEY: str`, `config.MAX_ROWS=200`, `config.MAX_STEPS=8`, `config.QUERY_TIMEOUT_S=10`, `config.get_llm() -> ChatOpenAI`.

- [ ] Pin phiên bản đã cài (langgraph, langchain-openai, fastapi, uvicorn, sqlalchemy, sqlglot, pandas, python-dotenv, pytest, httpx).
- [ ] Thêm `DATABASE_URL`, `ALLOWED_TABLES`, `AGENT_API_KEY` vào `.env.example`.
- [ ] Verify: `python -c "from app import config; print(config.ALLOWED_TABLES)"` → `{'sales'}`.

Commit: `chore: upgrade dependencies and add app config`

### Task 2: SQL guard + read-only DB

**Files:** Create `app/sql_guard.py`, `app/db.py`, `tests/conftest.py`, `tests/test_sql_guard.py`, `tests/test_db.py`

**Produces:**
- `sql_guard.guard(sql: str, allowed: set[str], dialect: str, max_rows: int) -> str` — raise `ValueError` (thông điệp tiếng Việt) khi vi phạm.
- `db.engine`, `db.DIALECT: str`, `db.run_query(sql: str, params: dict | None = None) -> list[dict]`, `db.safe_query(sql: str, max_rows: int = MAX_ROWS) -> tuple[str, list[dict]]`.
- `tests/conftest.py`: tạo SQLite tạm từ CSV, set env trước khi import `app`; fixture `fake_llm(responses)`.

Tests:
- [ ] Chấp nhận: `SELECT` thường (tự thêm `LIMIT 200`), CTE, `LIMIT 1000` → 200, `LIMIT 5` giữ nguyên.
- [ ] Từ chối: `DROP`, `INSERT`, `UPDATE`, `DELETE`, 2 statement (kể cả giấu sau comment), `PRAGMA`, `ATTACH`, `sqlite_master`, `pragma_table_info('sales')`, bảng ngoài whitelist, SQL rác.
- [ ] `run_query("DELETE FROM sales")` lỗi do DB read-only; `safe_query("SELECT * FROM sales")` trả 200 dòng.

Commit: `feat: add read-only database access with SQL guardrails`

### Task 3: Tools + LangGraph agent

**Files:** Create `app/tools.py`, `app/agent.py`, `tests/test_agent.py`

**Consumes:** `db.safe_query`, `config.get_llm`, `config.MAX_STEPS`.

**Produces:**
- Tool `run_sql(query)` và `make_chart(type, title, x, y, query)` — `response_format="content_and_artifact"`; artifact `{"sql": str}` / `{"sql": str, "chart": dict}`; lỗi → content `"Lỗi: ..."`, artifact `None`.
- `agent.stream_chat(message: str, history: list[dict]) -> Iterator[tuple[str, dict]]` — sự kiện `step`, `token`, `chart`, cuối cùng `done` (`{answer, charts, sql, usage}`).

Tests (fake LLM):
- [ ] run_sql → make_chart → trả lời: `done` có 2 SQL, 1 chart 3 dòng, `steps == 2`.
- [ ] LLM gửi `DROP TABLE sales` → tool trả lỗi, `sql` rỗng, bảng còn nguyên.
- [ ] `make_chart` với cột không tồn tại → lỗi trả cho LLM.
- [ ] LLM gọi tool mãi → dừng, answer xin lỗi.

Commit: `feat: add LangGraph analytics agent with SQL and chart tools`

### Task 4: Báo cáo KPI

**Files:** Create `app/report.py`, `tests/test_report.py`

**Produces:** `report.build_report(start: date, end: date, branch: str | None) -> dict` (`period`, `kpis`, `sections`, `summary`).

Tests:
- [ ] KPI năm 2019 và (Giza, 02/2020) khớp pandas.
- [ ] 5 section (dòng sản phẩm, chi nhánh, thanh toán, loại khách, theo tháng), mỗi section có `table` + `chart`.
- [ ] Khoảng không có dữ liệu → KPI 0, `sections == []`, không gọi LLM.

Commit: `feat: add KPI business report generation`

### Task 5: FastAPI endpoints

**Files:** Create `app/main.py`, `tests/test_api.py`

**Consumes:** `agent.stream_chat`, `report.build_report`, `db.run_query`.

Tests:
- [ ] `/health` 200; DB hỏng → 503.
- [ ] Thiếu/sai key → 401 `UNAUTHORIZED`; `AGENT_API_KEY` rỗng → 401.
- [ ] `/chat` message rỗng → 400 `INVALID_INPUT`; `/report` from > to → 400.
- [ ] `/chat` trả đúng schema; LLM lỗi → 502 `LLM_ERROR`.
- [ ] `/chat/stream` có `step`, `chart`, `done`, tiếng Việt không bị escape; LLM lỗi → event `error`.
- [ ] `/report` 200; DB lỗi → 503 `DB_ERROR`.

Commit: `feat: expose agent via FastAPI with auth and SSE streaming`

### Task 6: Eval

**Files:** Create `evals/__init__.py`, `evals/questions.json`, `evals/run.py`, `tests/test_eval_match.py`

**Produces:** `evals.run.matches(answer: str, expected) -> bool` (số: sai lệch ≤ 1%, hiểu cả `34,500.2` và `34.500,2`; chữ: chứa không phân biệt hoa thường).

- [ ] Test `matches`.
- [ ] 15 câu hỏi, mỗi SQL đáp án chạy được trên DB demo.

Commit: `test: add LLM accuracy eval set`

### Task 7: Docker + README

**Files:** Create `Dockerfile`, `.dockerignore`, `README.md`

- [ ] README: cài đặt, nạp DB, chạy, test, eval, hợp đồng API, ví dụ ASP.NET `HttpClient` (thường + SSE), lưu ý user DB read-only.
- [ ] Docker build chạy `setup_db.py`, CMD `uvicorn app.main:app`.

Commit: `docs: add README and Dockerfile`
