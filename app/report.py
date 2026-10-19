import json
import logging
from collections import defaultdict
from datetime import date

from langchain_core.messages import HumanMessage, SystemMessage

from app import config, db

log = logging.getLogger(__name__)

# (title, group-by column, chart type, top N or None). Fixed and trusted, so safe to put in SQL text.
SECTIONS = [
    ("Theo danh mục", "category", "bar", None),
    ("Theo khu vực", "region", "bar", None),
    ("Theo kênh bán", "channel", "pie", None),
    ("Theo phân khúc khách hàng", "customer_segment", "pie", None),
    ("Top 10 sản phẩm", "product_name", "bar", 10),
]
# shortcut: rows with a NULL cost count as zero cost (cost is optional in fact_sales); filter them out if tenants upload partial costs.
TOTALS = "SUM(revenue) AS revenue, SUM(revenue - COALESCE(cost, 0)) AS gross_profit, COUNT(*) AS orders"

REPORT_PROMPT = """Bạn là chuyên gia phân tích kết quả kinh doanh. Dựa trên số liệu JSON người dùng gửi, viết báo cáo bằng tiếng Việt, định dạng Markdown, gồm đúng hai phần:
## Nhận xét
(3-6 gạch đầu dòng: điểm mạnh, điểm yếu, xu hướng, điểm bất thường; luôn dẫn số liệu cụ thể)
## Đề xuất
(3-5 hành động cụ thể dựa trên nhận xét)
Đơn vị tiền là VND; viết số lớn dạng "12,5 tỷ" hoặc "830 triệu". Chỉ dùng số liệu được cung cấp, không bịa số."""


def _r(v) -> float:
    return round(float(v or 0), 2)


def build_report(start: date, end: date, region: str | None, token: str) -> dict:
    # Dates are date objects, so inlining them is safe. Params cross to the backend as JSON strings, bound as text;
    # @name is the placeholder style Npgsql and SQLite both read.
    where = f"WHERE txn_date BETWEEN '{start.isoformat()}' AND '{end.isoformat()}'" + (" AND region = @region" if region else "")
    params = {"region": region} if region else {}
    period = {"from": start.isoformat(), "to": end.isoformat(), "region": region}

    row = db.run_query(f"SELECT {TOTALS}, SUM(quantity) AS units, SUM(discount) AS discount FROM fact_sales {where}", token, params)[0]
    orders, revenue = row["orders"], _r(row["revenue"])
    kpis = {
        "revenue": revenue,
        "gross_profit": _r(row["gross_profit"]),
        "gross_margin_pct": _r(100 * row["gross_profit"] / row["revenue"]) if revenue else 0.0,
        "orders": orders,
        "units": _r(row["units"]),
        "discount": _r(row["discount"]),
        "avg_order_value": _r(row["revenue"] / orders) if orders else 0.0,
    }
    if not orders:
        return {"period": period, "kpis": kpis, "sections": [], "summary": "Không có dữ liệu bán hàng trong khoảng thời gian này."}

    sections = []
    for title, col, chart_type, top in SECTIONS:
        # Top N is sliced in Python: LIMIT / TOP / FETCH differ between databases.
        rows = db.run_query(f"SELECT {col}, {TOTALS} FROM fact_sales {where} GROUP BY {col} ORDER BY SUM(revenue) DESC", token, params)[:top]
        table = [{col: r[col], "revenue": _r(r["revenue"]), "gross_profit": _r(r["gross_profit"]), "orders": r["orders"]} for r in rows]
        sections.append(_section(title, col, chart_type, table))

    # Grouped by day in SQL (keeps the backend response small), then by month in Python: month-extraction SQL differs
    # between SQLite, Postgres and SQL Server.
    # shortcut: days past the backend's row cap (5000, ~13 years) are cut off; group by month in SQL if reports need longer ranges.
    monthly = defaultdict(lambda: {"revenue": 0.0, "gross_profit": 0.0, "orders": 0})
    for r in db.run_query(f"SELECT txn_date, {TOTALS} FROM fact_sales {where} GROUP BY txn_date", token, params):
        m = monthly[str(r["txn_date"])[:7]]
        m["revenue"] += float(r["revenue"])
        m["gross_profit"] += float(r["gross_profit"])
        m["orders"] += r["orders"]
    table = [{"month": k, "revenue": _r(v["revenue"]), "gross_profit": _r(v["gross_profit"]), "orders": v["orders"]} for k, v in sorted(monthly.items())]
    sections.append(_section("Doanh thu theo tháng", "month", "line", table))

    facts = {"period": period, "kpis": kpis, "sections": {s["title"]: s["table"] for s in sections}}
    summary = config.get_llm().invoke([SystemMessage(REPORT_PROMPT), HumanMessage(json.dumps(facts, ensure_ascii=False))]).text
    log.info("report period=%s orders=%d", period, orders)
    return {"period": period, "kpis": kpis, "sections": sections, "summary": summary}


def _section(title: str, x: str, chart_type: str, table: list[dict]) -> dict:
    return {"title": title, "table": table, "chart": {"type": chart_type, "title": title, "x": x, "y": "revenue", "data": table}}
