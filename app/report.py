import json
import logging
from collections import defaultdict
from datetime import date

from langchain_core.messages import HumanMessage, SystemMessage

from app import config, db

log = logging.getLogger(__name__)

# (title, group-by column, chart type). Fixed and trusted, so safe to put in SQL text.
SECTIONS = [
    ("Theo dòng sản phẩm", "ProductLine", "bar"),
    ("Theo chi nhánh", "Branch", "bar"),
    ("Theo phương thức thanh toán", "Payment", "pie"),
    ("Theo loại khách hàng", "CustomerType", "pie"),
]

REPORT_PROMPT = """Bạn là chuyên gia phân tích kết quả kinh doanh. Dựa trên số liệu JSON người dùng gửi, viết báo cáo bằng tiếng Việt, định dạng Markdown, gồm đúng hai phần:
## Nhận xét
(3-6 gạch đầu dòng: điểm mạnh, điểm yếu, xu hướng; luôn dẫn số liệu cụ thể)
## Đề xuất
(3-5 hành động cụ thể dựa trên nhận xét)
Chỉ dùng số liệu được cung cấp, không bịa số."""


def _r(v) -> float:
    return round(float(v or 0), 2)


def build_report(start: date, end: date, branch: str | None) -> dict:
    where = 'WHERE "Date" BETWEEN :start AND :end' + (' AND "Branch" = :branch' if branch else "")
    params = {"start": start.isoformat(), "end": end.isoformat(), "branch": branch}
    period = {"from": params["start"], "to": params["end"], "branch": branch}

    row = db.run_query(
        'SELECT SUM("Sales") AS revenue, SUM("GrossIncome") AS gross_income, COUNT(*) AS orders, AVG("Rating") AS avg_rating '
        f"FROM sales {where}",
        params,
    )[0]
    orders = row["orders"]
    kpis = {
        "revenue": _r(row["revenue"]),
        "gross_income": _r(row["gross_income"]),
        "orders": orders,
        "avg_order_value": _r(row["revenue"] / orders) if orders else 0.0,
        "avg_rating": _r(row["avg_rating"]),
    }
    if not orders:
        return {"period": period, "kpis": kpis, "sections": [], "summary": "Không có dữ liệu bán hàng trong khoảng thời gian này."}

    sections = []
    for title, col, chart_type in SECTIONS:
        rows = db.run_query(
            f'SELECT "{col}", SUM("Sales") AS "Sales", SUM("GrossIncome") AS "GrossIncome", COUNT(*) AS "Orders" '
            f'FROM sales {where} GROUP BY "{col}" ORDER BY SUM("Sales") DESC',
            params,
        )
        table = [{col: r[col], "Sales": _r(r["Sales"]), "GrossIncome": _r(r["GrossIncome"]), "Orders": r["Orders"]} for r in rows]
        sections.append(_section(title, col, chart_type, table))

    # Grouped by month in Python: month-extraction SQL differs between SQLite, Postgres and SQL Server.
    monthly = defaultdict(lambda: {"Sales": 0.0, "GrossIncome": 0.0, "Orders": 0})
    for r in db.run_query(f'SELECT "Date", "Sales", "GrossIncome" FROM sales {where}', params):
        m = monthly[str(r["Date"])[:7]]
        m["Sales"] += r["Sales"]
        m["GrossIncome"] += r["GrossIncome"]
        m["Orders"] += 1
    table = [{"Month": k, "Sales": _r(v["Sales"]), "GrossIncome": _r(v["GrossIncome"]), "Orders": v["Orders"]} for k, v in sorted(monthly.items())]
    sections.append(_section("Doanh thu theo tháng", "Month", "line", table))

    facts = {"period": period, "kpis": kpis, "sections": {s["title"]: s["table"] for s in sections}}
    summary = config.get_llm().invoke([SystemMessage(REPORT_PROMPT), HumanMessage(json.dumps(facts, ensure_ascii=False))]).content
    log.info("report period=%s orders=%d", period, orders)
    return {"period": period, "kpis": kpis, "sections": sections, "summary": summary}


def _section(title: str, x: str, chart_type: str, table: list[dict]) -> dict:
    return {"title": title, "table": table, "chart": {"type": chart_type, "title": title, "x": x, "y": "Sales", "data": table}}
