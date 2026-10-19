"""Accuracy eval against the real LLM in .env: python -m evals.run

Prints accuracy per question group, latency and token usage, and saves every answer to evals/results/<model>-<time>.json
so runs (different models, prompt changes) can be compared in the thesis report.
Data comes from business_data.db (python setup_db.py) through the in-process fake backend, not the real one.
"""
import json
import os
import re
import time
from collections import defaultdict
from pathlib import Path

from app import agent, config, db
from tests import fake_backend

UNITS = {"tỷ": 1e9, "triệu": 1e6, "nghìn": 1e3, "ngàn": 1e3}
REFUSAL = re.compile(r"không (có|thể|đủ|được|hỗ trợ|thực hiện|tìm thấy|chứa)|ngoài phạm vi")


def _numbers(text: str) -> list[float]:
    # Accept 34,500.25, the Vietnamese 34.500,25 style, and "233,1 tỷ" / "830 triệu".
    out = []
    for token, unit in re.findall(r"(\d[\d.,]*)\s*(tỷ|triệu|nghìn|ngàn)?", text.lower()):
        for candidate in (token.replace(",", ""), token.replace(".", "").replace(",", ".")):
            try:
                n = float(candidate.rstrip("."))
            except ValueError:
                continue
            out += [n, n * UNITS[unit]] if unit else [n]
    return out


def matches(answer: str, expected) -> bool:
    if isinstance(expected, (int, float)):
        return any(abs(n - abs(expected)) <= abs(expected) * 0.01 for n in _numbers(answer))
    return str(expected).lower() in answer.lower()


def check(case: dict, done: dict) -> tuple[bool, object]:
    if case.get("expect_refusal"):
        return bool(REFUSAL.search(done["answer"].lower())) and not done["charts"], "từ chối"
    if case.get("expect_chart"):
        return bool(done["charts"]), "có biểu đồ"
    expected = next(iter(db.run_query(case["sql"], fake_backend.DEMO_TOKEN)[0].values()))
    return matches(done["answer"], expected), expected


def main():
    # The eval measures the LLM, so it reads the local demo DB instead of needing the backend running.
    config.BACKEND_API_KEY, db._client = fake_backend.API_KEY, fake_backend.client(Path("business_data.db"))
    db.DIALECT = "sqlite"
    cases = json.loads((Path(__file__).parent / "questions.json").read_text(encoding="utf-8"))
    results, by_group = [], defaultdict(lambda: [0, 0])
    for i, case in enumerate(cases, 1):
        try:
            *_, (_, done) = agent.stream_chat(case["question"], case.get("history", []), fake_backend.DEMO_TOKEN)
        except Exception as e:  # one provider error must not abort the whole eval
            done = {"answer": f"<{type(e).__name__}: {str(e)[:150]}>", "charts": [], "sql": [], "usage": {}}
        ok, expected = check(case, done)
        by_group[case["group"]][0] += ok
        by_group[case["group"]][1] += 1
        results.append({**case, "expected": expected, "ok": ok, **done})
        print(f"[{'PASS' if ok else 'FAIL'}] {i:2}. ({case['group']}) {case['question']}\n        expected={expected!r}\n        answer={done['answer'][:200]!r}")

    passed = sum(r["ok"] for r in results)
    usage = [r["usage"] for r in results if r["usage"]]
    print("\nNhóm             Đúng")
    for group, (ok, n) in by_group.items():
        print(f"{group:<16} {ok:>2}/{n:<2} ({ok / n:.0%})")
    print(f"{'TỔNG':<16} {passed:>2}/{len(results):<2} ({passed / len(results):.0%})")
    if usage:
        print(f"Độ trễ TB: {sum(u['latency_ms'] for u in usage) / len(usage) / 1000:.1f}s · "
              f"token TB/câu: {sum(u.get('input_tokens', 0) for u in usage) // len(usage)} vào, "
              f"{sum(u.get('output_tokens', 0) for u in usage) // len(usage)} ra")

    model = re.sub(r"[^\w.-]", "_", os.getenv("OPENAI_MODEL", "model"))
    out = Path(__file__).parent / "results" / f"{model}-{time.strftime('%Y%m%d-%H%M')}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"Đã lưu chi tiết: {out}")


if __name__ == "__main__":
    main()
