"""LLM_PROVIDER=fake: a deterministic, offline chat model for integration and load tests (no API key, no network)."""
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

FAKE_SQL = "SELECT COUNT(*) AS orders, SUM(revenue) AS revenue FROM fact_sales"
REPORT_TEXT = "## Nhận xét\n- Câu trả lời từ LLM giả.\n## Đề xuất\n- Câu trả lời từ LLM giả."
USAGE = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}


class ScriptedLLM(BaseChatModel):
    """Chat: one run_sql call, then an answer quoting the result. Report (no tools bound): a fixed summary."""

    has_tools: bool = False

    @property
    def _llm_type(self) -> str:
        return "scripted-fake"

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"has_tools": True})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        last = messages[-1]
        if not self.has_tools:
            msg = AIMessage(REPORT_TEXT, usage_metadata=USAGE)
        elif isinstance(last, ToolMessage):
            msg = AIMessage(f"Theo dữ liệu: {str(last.content)[:500]}", usage_metadata=USAGE)
        else:
            msg = AIMessage("", tool_calls=[{"name": "run_sql", "args": {"query": FAKE_SQL}, "id": "fake_1"}], usage_metadata=USAGE)
        return ChatResult(generations=[ChatGeneration(message=msg)])
