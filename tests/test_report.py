from datetime import date

import pytest
from langchain_core.messages import AIMessage

from app.report import build_report
from tests.conftest import DEMO, OTHER


def expected(df, start, end, region=None):
    d = df[(df.txn_date >= start) & (df.txn_date <= end)]
    if region:
        d = d[d.region == region]
    return d


@pytest.mark.parametrize("start,end,region", [("2024-01-01", "2024-12-31", None), ("2025-10-01", "2025-10-31", "Miền Trung")])
def test_kpis_match_pandas(fake_llm, sales_df, start, end, region):
    fake_llm([AIMessage("## Nhận xét\n- ...\n## Đề xuất\n- ...")])
    rep = build_report(date.fromisoformat(start), date.fromisoformat(end), region, DEMO)
    d = expected(sales_df, start, end, region)
    gp = (d.revenue - d.cost).sum()

    k = rep["kpis"]
    assert k["orders"] == len(d) > 0
    assert k["revenue"] == pytest.approx(d.revenue.sum(), abs=0.01)
    assert k["gross_profit"] == pytest.approx(gp, abs=0.01)
    assert k["gross_margin_pct"] == pytest.approx(100 * gp / d.revenue.sum(), abs=0.01)
    assert k["units"] == d.quantity.sum()
    assert k["discount"] == pytest.approx(d.discount.sum(), abs=0.01)
    assert k["avg_order_value"] == pytest.approx(d.revenue.sum() / len(d), abs=0.01)
    assert rep["summary"].startswith("## Nhận xét")
    assert rep["period"] == {"from": start, "to": end, "region": region}


def test_sections_have_table_and_chart(fake_llm, sales_df):
    fake_llm([AIMessage("tóm tắt")])
    rep = build_report(date(2024, 1, 1), date(2024, 12, 31), None, DEMO)
    titles = [s["title"] for s in rep["sections"]]
    assert titles == ["Theo danh mục", "Theo khu vực", "Theo kênh bán", "Theo phân khúc khách hàng", "Top 10 sản phẩm", "Doanh thu theo tháng"]

    by_category = rep["sections"][0]
    d = expected(sales_df, "2024-01-01", "2024-12-31")
    top = d.groupby("category").revenue.sum().sort_values(ascending=False)
    assert by_category["table"][0]["category"] == top.index[0]
    assert by_category["table"][0]["revenue"] == pytest.approx(top.iloc[0], abs=0.01)
    assert by_category["chart"]["data"] == by_category["table"]
    assert len(rep["sections"][4]["table"]) == 10

    monthly = rep["sections"][-1]["table"]
    assert [m["month"] for m in monthly] == [f"2024-{i:02d}" for i in range(1, 13)]
    assert sum(m["orders"] for m in monthly) == len(d)


def test_empty_period_skips_llm(fake_llm):
    fake_llm([])  # any LLM call would raise StopIteration
    rep = build_report(date(2030, 1, 1), date(2030, 12, 31), None, DEMO)
    assert rep["kpis"] == {"revenue": 0.0, "gross_profit": 0.0, "gross_margin_pct": 0.0, "orders": 0, "units": 0.0,
                           "discount": 0.0, "avg_order_value": 0.0}
    assert rep["sections"] == []


def test_report_respects_token_scope(fake_llm):
    fake_llm([])
    rep = build_report(date(2024, 1, 1), date(2025, 12, 31), None, OTHER)
    assert rep["kpis"]["orders"] == 0 and rep["sections"] == []
