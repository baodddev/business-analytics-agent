import os
import tempfile
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "data" / "SuperMarketAnalysis.csv"

# Must run before any `app` import: app.config reads these at import time.
_db = Path(tempfile.mkdtemp()) / "test.db"
pd.read_csv(CSV).to_sql("sales", create_engine(f"sqlite:///{_db}"), index=False)
os.environ.update(
    DATABASE_URL=f"sqlite:///{_db.as_posix()}",
    ALLOWED_TABLES="sales",
    AGENT_API_KEY="test-key",
    OPENAI_API_KEY="unused",
    OPENAI_MODEL="unused",
)

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402

from app import config  # noqa: E402


class FakeLLM(GenericFakeChatModel):
    """Scripted chat model: returns the given AIMessages in order, ignores tool binding."""

    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture
def sales_df():
    return pd.read_csv(CSV)


@pytest.fixture
def fake_llm(monkeypatch):
    def install(responses):
        it = iter(responses)
        monkeypatch.setattr(config, "get_llm", lambda: FakeLLM(messages=it, disable_streaming=True))

    return install
