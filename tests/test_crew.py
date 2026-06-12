"""The orchestration itself, end to end with a scripted model: plan validation,
worker dispatch, the verifier gate, and honest refusal. These are the tests
that prove it is a crew, not a prompt."""

import os
import sqlite3
import tempfile

from app import db
from app.crew import Crew
from app.llm import ScriptedLLM, extract_json
from app.workers import DocWorker, SqlWorker


def _temp_db() -> str:
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.executescript("CREATE TABLE orders (id INTEGER PRIMARY KEY, total REAL);")
    conn.executemany("INSERT INTO orders VALUES (?,?)", [(1, 80.0), (2, 40.0), (3, 90.0)])
    conn.commit()
    conn.close()
    return path


def _crew(llm):
    return Crew(llm, SqlWorker(db.connect(_temp_db()), llm, max_retries=1), DocWorker())


def test_cross_source_question_uses_both_workers():
    llm = ScriptedLLM(
        plan={"steps": [
            {"worker": "docs", "subtask": "free shipping order threshold"},
            {"worker": "sql", "subtask": "count orders with total >= 75"},
        ], "reasoning": "policy gives the threshold, database counts orders"},
        sqls=["SELECT COUNT(*) AS qualifying FROM orders WHERE total >= 75"],
        answer="2 orders qualified for free shipping [sql-1], threshold $75 [shipping-policy].",
    )
    answer = _crew(llm).ask("How many orders qualified for free shipping?")
    assert answer.succeeded
    kinds = [e.kind for e in answer.trace.evidence]
    assert kinds == ["docs", "sql"]
    assert all(e.ok for e in answer.trace.evidence)
    assert "[sql-1]" in answer.text and "[shipping-policy]" in answer.text


def test_invalid_plan_steps_are_dropped():
    llm = ScriptedLLM(
        plan={"steps": [
            {"worker": "email", "subtask": "send a report"},     # unknown worker
            {"worker": "sql", "subtask": ""},                    # empty subtask
            {"worker": "sql", "subtask": "count orders"},
        ]},
        sqls=["SELECT COUNT(*) FROM orders"],
    )
    answer = _crew(llm).ask("how many orders?")
    assert answer.succeeded
    assert len(answer.trace.steps) == 1   # only the valid step survived


def test_empty_plan_is_an_honest_failure():
    llm = ScriptedLLM(plan={"steps": [], "reasoning": "no idea"})
    answer = _crew(llm).ask("what is the meaning of life?")
    assert answer.succeeded is False
    assert "could not map" in answer.text


def test_verifier_gate_refuses_after_the_retry_round():
    # Two insufficient verdicts in a row: the crew retries once (consuming a
    # second scripted query), then refuses honestly.
    bad = {"sufficient": False, "issues": ["policy threshold missing"],
           "missing": "the free-shipping threshold from the policy"}
    llm = ScriptedLLM(
        plan={"steps": [{"worker": "sql", "subtask": "count orders"}]},
        sqls=["SELECT COUNT(*) FROM orders", "SELECT COUNT(*) FROM orders"],
        verdicts=[bad, bad],
    )
    answer = _crew(llm).ask("How many orders qualified for free shipping?")
    assert answer.succeeded is False
    assert "cannot answer this reliably" in answer.text
    assert "threshold" in answer.text
    assert len(answer.trace.rounds) == 2


def test_sql_worker_sees_docs_evidence_as_context():
    # The free-shipping threshold lives in the policy docs; the SQL worker can
    # only use it if the orchestrator threads the docs evidence into its
    # context. This is the regression test for the live $50-guess failure.
    llm = ScriptedLLM(
        plan={"steps": [
            {"worker": "docs", "subtask": "free shipping order threshold"},
            {"worker": "sql", "subtask": "count orders above the threshold"},
        ]},
        sqls=["SELECT COUNT(*) FROM orders WHERE total >= 75"],
    )
    answer = _crew(llm).ask("How many orders qualified for free shipping?")
    assert answer.succeeded
    assert "$75.00" in llm.sql_subtasks_seen[0]   # the policy text reached the worker


def test_verifier_feedback_drives_the_retry():
    # Round 1 is rejected; round 2's SQL prompt must carry the verifier's
    # objection, and the corrected round is accepted.
    llm = ScriptedLLM(
        plan={"steps": [{"worker": "sql", "subtask": "count qualifying orders"}]},
        sqls=["SELECT COUNT(*) FROM orders WHERE total > 50",
              "SELECT COUNT(*) FROM orders WHERE total >= 75"],
        verdicts=[{"sufficient": False, "issues": ["threshold is 75, not 50"], "missing": ""}],
        answer="2 orders qualified [sql-1].",
    )
    answer = _crew(llm).ask("How many orders qualified for free shipping?")
    assert answer.succeeded
    assert len(answer.trace.rounds) == 2
    assert "verifier rejected" in llm.sql_subtasks_seen[1]
    assert "threshold is 75" in llm.sql_subtasks_seen[1]


def test_failed_worker_still_reaches_verifier():
    # The SQL worker exhausts its retries in both rounds; the crew must not
    # crash, and the final trace shows the failed evidence.
    bad = {"sufficient": False, "issues": ["sql failed"], "missing": "a working query"}
    llm = ScriptedLLM(
        plan={"steps": [{"worker": "sql", "subtask": "impossible"}]},
        sqls=["SELECT a FROM orders", "SELECT b FROM orders",
              "SELECT c FROM orders", "SELECT d FROM orders"],
        verdicts=[bad, bad],
    )
    answer = _crew(llm).ask("impossible question")
    assert answer.succeeded is False
    assert answer.trace.evidence[0].ok is False


def test_extract_json_handles_fences_and_prose():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Here you go: {"a": {"b": 2}} thanks') == {"a": {"b": 2}}


if __name__ == "__main__":
    import sys
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print("ok", fn.__name__)
    print(f"\n{len(fns)} passed")
    sys.exit(0)
