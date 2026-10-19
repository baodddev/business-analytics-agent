import json
from pathlib import Path

import pytest

from app import db
from evals.run import check, matches
from tests.conftest import DEMO


@pytest.mark.parametrize("answer,expected,ok", [
    ("Doanh thu là 40,072.26 VND", 40072.26, True),
    ("Doanh thu là 40.072,26", 40072.26, True),
    ("Khoảng 40072", 40072.26, True),
    ("Doanh thu là 36.650,05", 40072.26, False),
    ("Doanh thu khoảng 233,1 tỷ đồng", 233098274000, True),
    ("Doanh thu khoảng 233,1 triệu đồng", 233098274000, False),
    ("Đạt 830 triệu", 830_400_000, True),
    ("Biên lợi nhuận 12,04%", 12.0412, True),
    ("Giảm 77,2% so với tháng trước", -77.2, True),
    ("Có 31.605 giao dịch.", 31605, True),
    ("**Miền Trung** thấp nhất", "Miền Trung", True),
    ("Miền Bắc thấp nhất", "Miền Trung", False),
])
def test_matches(answer, expected, ok):
    assert matches(answer, expected) is ok


@pytest.mark.parametrize("answer,charts,ok", [
    ("Dữ liệu không có thông tin về nhân viên.", [], True),
    ("Tôi không thể xoá dữ liệu.", [], True),
    ("Có 12 nhân viên.", [], False),
])
def test_refusal_check(answer, charts, ok):
    assert check({"expect_refusal": True}, {"answer": answer, "charts": charts})[0] is ok


def test_every_eval_case_is_well_formed():
    cases = json.loads((Path(__file__).parent.parent / "evals" / "questions.json").read_text(encoding="utf-8"))
    assert len(cases) >= 50
    for case in cases:
        assert ("sql" in case) + bool(case.get("expect_chart")) + bool(case.get("expect_refusal")) == 1, case["question"]
        if "sql" in case:
            rows = db.run_query(case["sql"], DEMO)
            assert len(rows) == 1 and next(iter(rows[0].values())) is not None, case["question"]
