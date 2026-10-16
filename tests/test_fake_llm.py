from datetime import date

from app import agent, report
from tests.conftest import DEMO, SALES


def test_chat_runs_end_to_end_with_fake_llm(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    *_, (_, done) = agent.stream_chat("Tổng quan?", [], scope=DEMO)
    assert done["sql"] and done["answer"].startswith("Theo dữ liệu:") and str(len(SALES)) in done["answer"]
    assert done["usage"]["input_tokens"] == 200  # two LLM calls


def test_report_with_fake_llm(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    rep = report.build_report(date(2025, 1, 1), date(2025, 12, 31), None, scope=DEMO)
    assert rep["summary"].startswith("## Nhận xét")
