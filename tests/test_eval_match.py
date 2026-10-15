import json
from pathlib import Path

import pytest

from app import db
from evals.run import matches


@pytest.mark.parametrize("answer,expected,ok", [
    ("Doanh thu là 40,072.26 USD", 40072.26, True),
    ("Doanh thu là 40.072,26", 40072.26, True),
    ("Khoảng 40072", 40072.26, True),
    ("Doanh thu là 36.650,05", 40072.26, False),
    ("Có 1000 đơn hàng.", 1000, True),
    ("Chi nhánh **Giza** dẫn đầu", "Giza", True),
    ("Chi nhánh Cairo dẫn đầu", "Giza", False),
])
def test_matches(answer, expected, ok):
    assert matches(answer, expected) is ok


def test_every_eval_sql_returns_a_value():
    cases = json.loads((Path(__file__).parent.parent / "evals" / "questions.json").read_text(encoding="utf-8"))
    assert len(cases) == 15
    for case in cases:
        rows = db.run_query(case["sql"])
        assert rows and next(iter(rows[0].values())) is not None, case["question"]
