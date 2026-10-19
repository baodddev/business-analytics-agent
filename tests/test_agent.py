from langchain_core.messages import AIMessage, HumanMessage

from app import agent, config, db
from tests.conftest import DEMO, OTHER, SALES, FakeLLM


def call(name, i, **args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"call_{i}"}])


SCOPED = {"configurable": {"token": DEMO}}
BY_REGION = "SELECT region, SUM(revenue) AS revenue FROM fact_sales GROUP BY region"


def run(message="Doanh thu theo khu vực?", history=()):
    events = list(agent.stream_chat(message, list(history), DEMO))
    assert events[-1][0] == "done"
    return events, events[-1][1]


def test_query_then_chart_then_answer(fake_llm):
    fake_llm([
        call("run_sql", 1, query=BY_REGION),
        call("make_chart", 2, type="bar", title="Doanh thu theo khu vực", x="region", y="revenue", query=BY_REGION),
        AIMessage("**Miền Bắc** dẫn đầu.", usage_metadata={"input_tokens": 900, "output_tokens": 40, "total_tokens": 940}),
    ])
    events, done = run()
    assert done["answer"] == "**Miền Bắc** dẫn đầu."
    assert len(done["sql"]) == 2 and done["sql"][0].endswith("LIMIT 200")
    assert len(done["charts"]) == 1 and len(done["charts"][0]["data"]) == 3
    assert done["usage"]["steps"] == 2
    assert (done["usage"]["input_tokens"], done["usage"]["output_tokens"]) == (900, 40)
    kinds = [e for e, _ in events]
    assert kinds.count("step") == 2 and "chart" in kinds


def test_answer_given_as_content_blocks_becomes_text(fake_llm):
    # Gemini returns content as a list of blocks instead of a str.
    fake_llm([AIMessage([{"type": "text", "text": "Giza "}, {"type": "text", "text": "dẫn đầu."}])])
    events, done = run()
    assert done["answer"] == "Giza dẫn đầu."
    assert ("token", {"text": "Giza dẫn đầu."}) in events


def test_blocked_sql_goes_back_to_llm(fake_llm):
    fake_llm([call("run_sql", 1, query="DROP TABLE fact_sales"), AIMessage("Không thể thực hiện.")])
    _, done = run()
    assert done["sql"] == [] and done["answer"] == "Không thể thực hiện."
    assert db.run_query("SELECT COUNT(*) AS n FROM fact_sales", DEMO) == [{"n": len(SALES)}]


def test_chart_with_unknown_column_is_an_error_for_llm(fake_llm):
    fake_llm([call("make_chart", 1, type="bar", title="t", x="Nope", y="revenue", query=BY_REGION), AIMessage("ok")])
    _, done = run()
    assert done["charts"] == [] and done["answer"] == "ok"


def test_stops_after_max_steps(fake_llm):
    fake_llm([call("run_sql", i, query="SELECT 1 FROM fact_sales") for i in range(50)])
    _, done = run()
    assert done["answer"] == agent.GIVE_UP


def test_stops_when_request_deadline_passes(monkeypatch):
    script = iter([call("run_sql", i, query="SELECT 1 FROM fact_sales") for i in range(10)])
    monkeypatch.setattr(config, "get_llm", lambda: FakeLLM(messages=script, disable_streaming=True))
    monkeypatch.setattr(config, "REQUEST_TIMEOUT_S", -1)
    _, done = run()
    assert done["answer"] == agent.TIMED_OUT
    assert len(list(script)) == 9  # only the first LLM call ran


def test_empty_final_answer_gets_fallback(fake_llm):
    fake_llm([AIMessage("")])
    _, done = run()
    assert done["answer"] == agent.NO_ANSWER


def test_large_result_is_trimmed_for_llm_but_chart_keeps_all_rows():
    from app.tools import make_chart, run_sql

    msg = run_sql.invoke({"type": "tool_call", "name": "run_sql", "id": "1", "args": {"query": "SELECT * FROM fact_sales"}}, config=SCOPED)
    assert "50/200" in msg.content and msg.content.count('"product_code"') == 50
    by_day = "SELECT txn_date, SUM(revenue) AS revenue FROM fact_sales GROUP BY txn_date"
    chart = make_chart.invoke({"type": "tool_call", "name": "make_chart", "id": "2",
                               "args": {"type": "line", "title": "t", "x": "txn_date", "y": "revenue", "query": by_day}}, config=SCOPED)
    assert len(chart.artifact["chart"]["data"]) == 200


def test_history_is_trimmed_to_last_10_turns(monkeypatch):
    seen = []

    class Recording(FakeLLM):
        def _generate(self, messages, *args, **kwargs):
            seen.append(messages)
            return super()._generate(messages, *args, **kwargs)

    monkeypatch.setattr(config, "get_llm", lambda: Recording(messages=iter([AIMessage("ok")]), disable_streaming=True))
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(30)]
    run("câu mới", history)
    sent = seen[0]
    assert [m.content for m in sent[1:-1]] == [f"m{i}" for i in range(10, 30)]
    assert isinstance(sent[-1], HumanMessage) and sent[-1].content == "câu mới"


def test_tools_use_token_from_config(monkeypatch):
    seen = []

    class Recording(FakeLLM):
        def _generate(self, messages, *a, **k):
            seen.append(messages)
            return super()._generate(messages, *a, **k)

    script = iter([call("run_sql", 1, query="SELECT COUNT(*) AS n FROM fact_sales"), AIMessage("ok")])
    monkeypatch.setattr(config, "get_llm", lambda: Recording(messages=script, disable_streaming=True))
    list(agent.stream_chat("x", [], OTHER))  # OTHER: dataset with no rows
    assert seen[1][-1].content == '[{"n": 0}]'


def test_schema_text_describes_scope_only():
    text = agent.schema_text(OTHER)
    assert "tenant_id" not in text and "Giá trị của region" not in text  # no rows -> no category values
    assert "Miền Bắc" in agent.schema_text(DEMO)


def count_backend_calls(monkeypatch, drop_scope=False):
    calls, real = [], db.query

    def counting(*a, **k):
        calls.append(a[0])
        res = real(*a, **k)
        return {"rows": res["rows"]} if drop_scope else res

    monkeypatch.setattr(db, "query", counting)
    monkeypatch.setattr(agent, "_schemas", {})
    return calls


def test_schema_cached_per_backend_scope(monkeypatch):
    calls = count_backend_calls(monkeypatch)
    first = agent.schema_text(DEMO)
    built = len(calls)
    assert built > 1 and agent.schema_text(DEMO) == first and len(calls) == built + 1  # hit: only the sample query
    assert agent.schema_text(OTHER) != first  # another dataset never gets the cached text


def test_schema_cache_expires(monkeypatch):
    calls = count_backend_calls(monkeypatch)
    agent.schema_text(DEMO)
    built = len(calls)
    monkeypatch.setattr(agent.time, "time", lambda: 10**10)  # far-future 10-minute bucket
    agent.schema_text(DEMO)
    assert len(calls) == 2 * built


def test_no_cache_without_backend_scope(monkeypatch):
    calls = count_backend_calls(monkeypatch, drop_scope=True)
    agent.schema_text(DEMO)
    built = len(calls)
    agent.schema_text(DEMO)
    assert len(calls) == 2 * built and agent._schemas == {}


def test_closing_stream_stops_llm_calls(monkeypatch):
    calls = []

    class Counting(FakeLLM):
        def _generate(self, *a, **k):
            calls.append(1)
            return super()._generate(*a, **k)

    script = iter([call("run_sql", i, query="SELECT 1 FROM fact_sales") for i in range(10)])
    monkeypatch.setattr(config, "get_llm", lambda: Counting(messages=script, disable_streaming=True))
    gen = agent.stream_chat("x", [], DEMO)
    next(e for e in gen if e[0] == "step")
    gen.close()  # what Starlette does when the SSE client disconnects
    assert len(calls) == 1
