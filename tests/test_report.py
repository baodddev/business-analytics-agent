from datetime import date

import pytest
from langchain_core.messages import AIMessage

from app.report import build_report


def expected(df, start, end, branch=None):
    d = df[(df.Date >= start) & (df.Date <= end)]
    if branch:
        d = d[d.Branch == branch]
    return d


@pytest.mark.parametrize("start,end,branch", [("2019-01-01", "2019-12-31", None), ("2020-02-01", "2020-02-29", "Giza")])
def test_kpis_match_pandas(fake_llm, sales_df, start, end, branch):
    fake_llm([AIMessage("## Nhận xét\n- ...\n## Đề xuất\n- ...")])
    rep = build_report(date.fromisoformat(start), date.fromisoformat(end), branch)
    d = expected(sales_df, start, end, branch)

    k = rep["kpis"]
    assert k["orders"] == len(d) > 0
    assert k["revenue"] == pytest.approx(d.Sales.sum(), abs=0.01)
    assert k["gross_income"] == pytest.approx(d.GrossIncome.sum(), abs=0.01)
    assert k["avg_order_value"] == pytest.approx(d.Sales.sum() / len(d), abs=0.01)
    assert k["avg_rating"] == pytest.approx(d.Rating.mean(), abs=0.01)
    assert rep["summary"].startswith("## Nhận xét")
    assert rep["period"] == {"from": start, "to": end, "branch": branch}


def test_sections_have_table_and_chart(fake_llm, sales_df):
    fake_llm([AIMessage("tóm tắt")])
    rep = build_report(date(2019, 1, 1), date(2019, 12, 31), None)
    titles = [s["title"] for s in rep["sections"]]
    assert titles == ["Theo dòng sản phẩm", "Theo chi nhánh", "Theo phương thức thanh toán", "Theo loại khách hàng", "Doanh thu theo tháng"]

    by_product = rep["sections"][0]
    d = expected(sales_df, "2019-01-01", "2019-12-31")
    top = d.groupby("ProductLine").Sales.sum().sort_values(ascending=False)
    assert by_product["table"][0]["ProductLine"] == top.index[0]
    assert by_product["table"][0]["Sales"] == pytest.approx(top.iloc[0], abs=0.01)
    assert by_product["chart"]["data"] == by_product["table"]

    monthly = rep["sections"][-1]["table"]
    assert [m["Month"] for m in monthly] == [f"2019-{i:02d}" for i in range(1, 13)]
    assert sum(m["Orders"] for m in monthly) == len(d)


def test_empty_period_skips_llm(fake_llm):
    fake_llm([])  # any LLM call would raise StopIteration
    rep = build_report(date(2030, 1, 1), date(2030, 12, 31), None)
    assert rep["kpis"] == {"revenue": 0.0, "gross_income": 0.0, "orders": 0, "avg_order_value": 0.0, "avg_rating": 0.0}
    assert rep["sections"] == []
