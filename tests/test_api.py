import json

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app import config, db
from app.main import app
from tests.conftest import DEMO, OTHER, FakeLLM

client = TestClient(app, raise_server_exceptions=False)
KEY = {"X-API-Key": "test-key", "X-Data-Token": DEMO}
BY_REGION = "SELECT region, SUM(revenue) AS revenue FROM fact_sales GROUP BY region"


def script():
    return [
        AIMessage("", tool_calls=[{"name": "make_chart", "id": "c1", "args": {
            "type": "bar", "title": "Doanh thu theo khu vực", "x": "region", "y": "revenue", "query": BY_REGION}}]),
        AIMessage("**Miền Bắc** dẫn đầu doanh thu."),
    ]


class Failing(FakeLLM):
    def _generate(self, *args, **kwargs):
        raise openai.APITimeoutError(request=httpx.Request("POST", "http://llm"))


@pytest.fixture
def llm_down(monkeypatch):
    monkeypatch.setattr(config, "get_llm", lambda: Failing(messages=iter([]), disable_streaming=True))


@pytest.fixture
def db_down(monkeypatch):
    def boom(*args, **kwargs):
        raise db.BackendError("Không gọi được backend: connection refused")

    monkeypatch.setattr(db, "run_query", boom)


def sse_events(text):
    events = []
    for block in text.strip().split("\n\n"):
        event, data = block.split("\n", 1)
        events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}])
def test_rejects_bad_api_key(headers):
    r = client.post("/chat", json={"message": "hi"}, headers=headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"


def test_empty_configured_key_rejects_everything(monkeypatch):
    monkeypatch.setattr(config, "AGENT_API_KEY", "")
    assert client.post("/chat", json={"message": "hi"}, headers={"X-API-Key": ""}).status_code == 401


@pytest.mark.parametrize("path,body", [
    ("/chat", {"message": ""}),
    ("/chat", {"message": "x" * 2001}),
    ("/chat", {"message": "hi", "history": [{"role": "system", "content": "x"}]}),
    ("/chat", {"message": "hi", "history": [{"role": "user", "content": "x" * 8001}]}),
    ("/chat", {"message": "hi", "history": [{"role": "user", "content": "x"}] * 51}),
    ("/report", {"from": "2025-03-01", "to": "2025-01-01"}),
    ("/report", {"from": "not-a-date", "to": "2025-01-01"}),
])
def test_invalid_input(path, body):
    r = client.post(path, json=body, headers=KEY)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_INPUT"


def test_malformed_json():
    r = client.post("/chat", content=b"{not json", headers={**KEY, "Content-Type": "application/json"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_INPUT"


def test_chat(fake_llm):
    fake_llm(script())
    r = client.post("/chat", json={"message": "Khu vực nào doanh thu cao nhất?"}, headers=KEY)
    body = r.json()
    assert r.status_code == 200
    assert set(body) == {"answer", "charts", "sql", "usage"}
    assert body["answer"].startswith("**Miền Bắc**")
    assert body["charts"][0]["type"] == "bar" and len(body["charts"][0]["data"]) == 3


def test_chat_llm_down(llm_down):
    r = client.post("/chat", json={"message": "hi"}, headers=KEY)
    assert r.status_code == 502 and r.json()["error"]["code"] == "LLM_ERROR"


@pytest.mark.parametrize("error", [
    "quota",  # ChatGoogleGenerativeAIError
    "timeout",  # raw httpx error the Gemini client does not wrap
])
def test_chat_gemini_errors_are_502(monkeypatch, error):
    from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError

    exc = ChatGoogleGenerativeAIError("quota exceeded") if error == "quota" else httpx.ConnectTimeout("timed out")

    class GeminiFailing(FakeLLM):
        def _generate(self, *args, **kwargs):
            raise exc

    monkeypatch.setattr(config, "get_llm", lambda: GeminiFailing(messages=iter([]), disable_streaming=True))
    r = client.post("/chat", json={"message": "hi"}, headers=KEY)
    assert r.status_code == 502 and r.json()["error"]["code"] == "LLM_ERROR"


def test_chat_stream(fake_llm):
    fake_llm(script())
    r = client.post("/chat/stream", json={"message": "Khu vực nào doanh thu cao nhất?"}, headers=KEY)
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "Miền Bắc" in r.text  # Vietnamese is not \u-escaped
    events = sse_events(r.text)
    kinds = [e for e, _ in events]
    assert kinds[0] == "step" and "chart" in kinds and "token" in kinds and kinds[-1] == "done"
    assert events[-1][1]["answer"].startswith("**Miền Bắc**")


def test_chat_stream_llm_down(llm_down):
    events = sse_events(client.post("/chat/stream", json={"message": "hi"}, headers=KEY).text)
    assert events == [("error", {"code": "LLM_ERROR", "message": "Xử lý thất bại, vui lòng thử lại."})]


def test_report(fake_llm):
    fake_llm([AIMessage("## Nhận xét\n- ...")])
    r = client.post("/report", json={"from": "2025-01-01", "to": "2025-03-31", "region": "Miền Trung"}, headers=KEY)
    assert r.status_code == 200
    assert set(r.json()) == {"period", "kpis", "sections", "summary"}


def test_report_db_down(db_down):
    r = client.post("/report", json={"from": "2025-01-01", "to": "2025-03-31", "region": "Miền Trung"}, headers=KEY)
    assert r.status_code == 503 and r.json()["error"]["code"] == "DB_ERROR"


def test_data_token_required():
    for path, body in [("/chat", {"message": "hi"}), ("/chat/stream", {"message": "hi"}),
                       ("/report", {"from": "2025-01-01", "to": "2025-01-31"})]:
        r = client.post(path, json=body, headers={"X-API-Key": "test-key"})
        assert r.status_code == 400 and r.json()["error"]["message"] == "X-Data-Token là bắt buộc"


@pytest.mark.parametrize("token,points", [(DEMO, 3), (OTHER, 0)])
def test_chat_reads_only_the_token_scope(fake_llm, token, points):
    fake_llm(script())
    r = client.post("/chat", json={"message": "Khu vực nào doanh thu cao nhất?"}, headers={**KEY, "X-Data-Token": token})
    assert r.status_code == 200 and len(r.json()["charts"][0]["data"]) == points


def test_report_with_empty_scope(fake_llm):
    fake_llm([])  # empty dataset -> no LLM call
    r = client.post("/report", json={"from": "2025-01-01", "to": "2025-03-31"}, headers={**KEY, "X-Data-Token": OTHER})
    assert r.status_code == 200 and r.json()["kpis"]["orders"] == 0


def test_token_rejected_by_backend_is_db_error():
    r = client.post("/chat", json={"message": "hi"}, headers={**KEY, "X-Data-Token": "forged-token"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "DB_ERROR"


def test_request_log_has_trace_id(caplog):
    with caplog.at_level("INFO"):
        client.get("/health", headers={"traceparent": "00-abc-def-01"})
    assert any("trace=00-abc-def-01" in m and "path=/health" in m for m in caplog.messages)
