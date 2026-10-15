import os

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///business_data.db")
ALLOWED_TABLES = {t.strip().lower() for t in os.getenv("ALLOWED_TABLES", "sales").split(",") if t.strip()}
AGENT_API_KEY = os.getenv("AGENT_API_KEY", "")
MAX_ROWS = 200
MAX_STEPS = 8
QUERY_TIMEOUT_S = 10


def get_llm():
    return ChatOpenAI(
        model=os.environ["OPENAI_MODEL"],
        base_url=os.getenv("OPENAI_BASE_URL"),
        api_key=os.environ["OPENAI_API_KEY"],
        timeout=60,
        max_retries=2,
    )
