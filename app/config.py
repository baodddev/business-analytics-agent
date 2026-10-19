import os

import httpx
import openai
from dotenv import load_dotenv
from google.genai import errors as genai_errors
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai._common import GoogleGenerativeAIError
from langchain_openai import ChatOpenAI

from app.fake_llm import ScriptedLLM

load_dotenv()

BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:5000")
# Shared secret the agent sends to the backend's query endpoint in X-API-Key.
BACKEND_API_KEY = os.getenv("BACKEND_API_KEY", "")
# SQL dialect of the backend's database (sqlglot name): the guard parses with it and the prompt names it.
SQL_DIALECT = os.getenv("SQL_DIALECT", "postgres")
ALLOWED_TABLES = {t.strip().lower() for t in os.getenv("ALLOWED_TABLES", "fact_sales").split(",") if t.strip()}
AGENT_API_KEY = os.getenv("AGENT_API_KEY", "")
MAX_ROWS = 200  # rows a query may return (charts use all of them)
LLM_ROWS = 50  # rows of a query result put into the LLM context
MAX_STEPS = 8
QUERY_TIMEOUT_S = 10  # enforced by the backend's DB role; the HTTP call waits a little longer
# Checked between agent steps, so the hard bound is this plus one LLM call (LLM_TIMEOUT_S x retries).
REQUEST_TIMEOUT_S = 90
LLM_TIMEOUT_S = 30


# httpx.TransportError: the Gemini client lets timeouts/connection errors through unwrapped. Backend calls
# use httpx too, but db.run_query wraps their errors in BackendError.
LLM_ERRORS = (openai.APIError, GoogleGenerativeAIError, genai_errors.APIError, httpx.TransportError)


def get_llm():
    if os.getenv("LLM_PROVIDER") == "fake":  # read per call so tests can switch it with monkeypatch.setenv
        return ScriptedLLM()
    if "generativelanguage.googleapis.com" in os.getenv("OPENAI_BASE_URL", ""):
        # Gemini 3+ rejects tool calls sent back without their thought_signature, which the OpenAI-compatible client drops.
        # max_retries here is google-genai's total `attempts` (not retries): 4 = 1 try + 3 retries with backoff,
        # since Gemini often answers 503 "high demand" and each question needs several calls.
        return ChatGoogleGenerativeAI(model=os.environ["OPENAI_MODEL"], api_key=os.environ["OPENAI_API_KEY"], timeout=LLM_TIMEOUT_S, max_retries=4)
    return ChatOpenAI(
        model=os.environ["OPENAI_MODEL"],
        base_url=os.getenv("OPENAI_BASE_URL"),
        api_key=os.environ["OPENAI_API_KEY"],
        timeout=LLM_TIMEOUT_S,
        max_retries=2,
        stream_usage=True,  # the graph streams, and token counts only arrive in streamed responses when asked for
    )
