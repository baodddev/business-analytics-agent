import os

import openai
from dotenv import load_dotenv
from google.genai import errors as genai_errors
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai._common import GoogleGenerativeAIError
from langchain_openai import ChatOpenAI

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///business_data.db")
ALLOWED_TABLES = {t.strip().lower() for t in os.getenv("ALLOWED_TABLES", "sales").split(",") if t.strip()}
AGENT_API_KEY = os.getenv("AGENT_API_KEY", "")
MAX_ROWS = 200
MAX_STEPS = 8
QUERY_TIMEOUT_S = 10


LLM_ERRORS = (openai.APIError, GoogleGenerativeAIError, genai_errors.APIError)


def get_llm():
    if "generativelanguage.googleapis.com" in os.getenv("OPENAI_BASE_URL", ""):
        # Gemini 3+ rejects tool calls sent back without their thought_signature, which the OpenAI-compatible client drops.
        return ChatGoogleGenerativeAI(model=os.environ["OPENAI_MODEL"], api_key=os.environ["OPENAI_API_KEY"], timeout=60, max_retries=2)
    return ChatOpenAI(
        model=os.environ["OPENAI_MODEL"],
        base_url=os.getenv("OPENAI_BASE_URL"),
        api_key=os.environ["OPENAI_API_KEY"],
        timeout=60,
        max_retries=2,
    )
