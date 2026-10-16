from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from app import config


def test_gemini_endpoint_uses_native_client(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    llm = config.get_llm()
    assert isinstance(llm, ChatGoogleGenerativeAI)
    assert llm.max_retries == 4  # google-genai treats this as total attempts


def test_other_endpoints_use_openai_client(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:11434/v1")
    assert isinstance(config.get_llm(), ChatOpenAI)
