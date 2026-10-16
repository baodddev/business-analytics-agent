"""Accuracy eval against the real LLM in .env: python -m evals.run"""
import json
import re
from pathlib import Path

from app import agent, db


def _numbers(text: str) -> list[float]:
    # Accept both 34,500.25 and the Vietnamese 34.500,25 style.
    out = []
    for token in re.findall(r"\d[\d.,]*", text):
        for candidate in (token.replace(",", ""), token.replace(".", "").replace(",", ".")):
            try:
                out.append(float(candidate.rstrip(".")))
            except ValueError:
                pass
    return out


def matches(answer: str, expected) -> bool:
    if isinstance(expected, (int, float)):
        return any(abs(n - expected) <= abs(expected) * 0.01 for n in _numbers(answer))
    return str(expected).lower() in answer.lower()


def main():
    cases = json.loads((Path(__file__).parent / "questions.json").read_text(encoding="utf-8"))
    passed = 0
    for i, case in enumerate(cases, 1):
        expected = next(iter(db.run_query(case["sql"])[0].values()))
        try:
            *_, (_, done) = agent.stream_chat(case["question"], [])
        except Exception as e:  # one provider error must not abort the whole eval
            done = {"answer": f"<{type(e).__name__}: {str(e)[:150]}>"}
        ok = matches(done["answer"], expected)
        passed += ok
        print(f"[{'PASS' if ok else 'FAIL'}] {i:2}. {case['question']}\n        expected={expected!r}\n        answer={done['answer'][:200]!r}")
    print(f"\nAccuracy: {passed}/{len(cases)} ({passed / len(cases):.0%})")


if __name__ == "__main__":
    main()
