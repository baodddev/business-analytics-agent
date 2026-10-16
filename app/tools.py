import json
from typing import Literal

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from sqlalchemy.exc import SQLAlchemyError

from app import config, db


def _scope(run_config: RunnableConfig) -> db.Scope | None:
    # stream_chat passes the request scope here; LangChain injects run_config and keeps it out of the tool schema.
    return run_config.get("configurable", {}).get("scope")


def _error(e: Exception) -> tuple[str, None]:
    # The LLM reads this and retries; the first line drops SQLAlchemy's echo of the SQL.
    return f"Lỗi: {str(e).splitlines()[0]}", None


@tool(response_format="content_and_artifact")
def run_sql(query: str, run_config: RunnableConfig):
    """Chạy đúng 1 câu SELECT trên database và trả kết quả dạng JSON (tối đa 200 dòng)."""
    try:
        sql, rows = db.safe_query(query, scope=_scope(run_config))
    except (ValueError, SQLAlchemyError) as e:
        return _error(e)
    content = json.dumps(rows[: config.LLM_ROWS], ensure_ascii=False, default=str)
    if len(rows) > config.LLM_ROWS:
        # Keeps the context small: a raw SELECT * would otherwise add ~25k tokens per step.
        content += f"\n(Chỉ hiển thị {config.LLM_ROWS}/{len(rows)} dòng đầu. Hãy dùng GROUP BY/SUM/COUNT hoặc LIMIT để thu gọn kết quả.)"
    return content, {"sql": sql}


@tool(response_format="content_and_artifact")
def make_chart(type: Literal["bar", "line", "pie"], title: str, x: str, y: str, query: str, run_config: RunnableConfig):
    """Tạo biểu đồ cho người dùng. `query` là câu SELECT trả về cột `x` (nhãn) và cột `y` (giá trị số).
    bar: so sánh giữa các nhóm, line: xu hướng theo thời gian, pie: tỉ trọng."""
    try:
        sql, rows = db.safe_query(query, scope=_scope(run_config))
    except (ValueError, SQLAlchemyError) as e:
        return _error(e)
    if rows and not {x, y} <= rows[0].keys():
        return f"Lỗi: kết quả truy vấn không có cột '{x}' và '{y}'. Các cột hiện có: {', '.join(rows[0])}.", None
    chart = {"type": type, "title": title, "x": x, "y": y, "data": rows}
    return f"Đã tạo biểu đồ '{title}' ({len(rows)} điểm dữ liệu).", {"sql": sql, "chart": chart}


TOOLS = [run_sql, make_chart]
