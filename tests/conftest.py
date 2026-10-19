import os
import tempfile
from pathlib import Path

import pytest

import setup_db

# Must run before any `app` import: app.config reads these at import time.
_db = Path(tempfile.mkdtemp()) / "test.db"
SALES = setup_db.build(_db)
os.environ.update(
    BACKEND_API_KEY="backend-key",
    SQL_DIALECT="sqlite",
    ALLOWED_TABLES="fact_sales",
    AGENT_API_KEY="test-key",
    OPENAI_API_KEY="unused",
    OPENAI_MODEL="unused",
)

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402

from app import config, db  # noqa: E402
from tests import fake_backend  # noqa: E402

db._client = fake_backend.client(_db)
DEMO = fake_backend.DEMO_TOKEN  # the whole demo table
OTHER = fake_backend.EMPTY_TOKEN  # a dataset with no rows


class FakeLLM(GenericFakeChatModel):
    """Scripted chat model: returns the given AIMessages in order, ignores tool binding."""

    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture
def sales_df():
    return SALES.copy()


@pytest.fixture
def fake_llm(monkeypatch):
    def install(responses):
        it = iter(responses)
        monkeypatch.setattr(config, "get_llm", lambda: FakeLLM(messages=it, disable_streaming=True))

    return install
