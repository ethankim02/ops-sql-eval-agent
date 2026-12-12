import json
from types import SimpleNamespace

from opssql import evaluate, mutations
from opssql.agent import ClaudeGenerator, GoldGenerator, ReplayGenerator


def test_gold_generator_scores_every_question(con):
    qs = evaluate.load_questions()
    assert len(qs) == 40 and len({q["id"] for q in qs}) == 40
    recs = evaluate.run(GoldGenerator(), qs, evaluate.Scorer(con), progress=None)
    assert all(r["final"]["correct"] for r in recs)


def test_labels_for_typical_mistakes(con):
    sc = evaluate.Scorer(con)
    q = {"id": "t", "gold": "SELECT count(*) FROM orders WHERE order_status = 'canceled'"}
    assert sc.score(q, "SELECT count(*) FROM orders")["labels"] == ["wrong_filter"]
    assert sc.score(q, "SELECT count(*) FROM order WHERE status = 'x'")["labels"][0] in ("parse_error", "unknown_identifier")
    assert sc.score(q, "DELETE FROM orders")["labels"] == ["unsafe_sql"]
    assert sc.score(q, None)["labels"] == ["no_sql"]
    assert sc.score(q, "SELECT 1", stop_reason="refusal")["labels"] == ["refusal"]
    q2 = {"id": "t2", "gold": "SELECT avg(price) FROM order_items"}
    assert sc.score(q2, "SELECT sum(price) FROM order_items")["labels"] == ["wrong_aggregation"]


def test_replay_reproduces_a_saved_run(con, tmp_path):
    qs = evaluate.load_questions()[:3]
    sc = evaluate.Scorer(con)
    recs = evaluate.run(GoldGenerator(), qs, sc, progress=None)
    path = tmp_path / "run.jsonl"
    evaluate.save_run(recs, path)
    again = evaluate.run(ReplayGenerator(path), qs, sc, progress=None)
    assert [r["final"] for r in again] == [r["final"] for r in recs]
    assert "Execution accuracy" in evaluate.report("x", again)


def test_planted_errors_get_the_planted_label(con):
    res = mutations.evaluate_taxonomy(evaluate.load_questions(), evaluate.Scorer(con))
    detected = [r for r in res["rows"] if not r["correct"]]
    hits = sum(r["labels"][0] == r["expected"] for r in detected)
    assert len(detected) > 100 and hits / len(detected) > 0.9


class FakeClient:
    """Stands in for anthropic.Anthropic: first answer fails to run, second is right."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        text = json.dumps({"sql": self.answers.pop(0), "assumptions": ""})
        usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0, cache_read_input_tokens=100)
        return SimpleNamespace(
            stop_reason="end_turn", model="claude-opus-5-5", usage=usage, content=[SimpleNamespace(type="text", text=text)]
        )


def test_claude_generator_request_shape_and_self_repair(con):
    fake = FakeClient(["SELECT count(*) FROM order", "SELECT count(*) FROM orders"])
    gen = ClaudeGenerator("TABLE orders", client=fake)
    q = {"id": "q01", "question": "How many orders?", "gold": "SELECT count(*) FROM orders"}
    rec = evaluate.run(gen, [q], evaluate.Scorer(con), progress=None)[0]
    assert not rec["first"]["correct"] and rec["final"]["correct"]
    first, second = fake.calls
    assert first["model"] == "claude-opus-5-5"
    assert first["thinking"] == {"type": "adaptive"}
    assert first["output_config"]["format"]["type"] == "json_schema"
    assert first["fallbacks"] == "default"
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    # The repair turn carries the assistant turn and the database error.
    assert [m["role"] for m in second["messages"]] == ["user", "assistant", "user"]
    assert "failed" in second["messages"][2]["content"]
