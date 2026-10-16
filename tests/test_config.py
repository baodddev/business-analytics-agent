from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from app import config


def test_gemini_endpoint_uses_native_client(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    assert isinstance(config.get_llm(), ChatGoogleGenerativeAI)


def test_other_endpoints_use_openai_client(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:11434/v1")
    assert isinstance(config.get_llm(), ChatOpenAI)
