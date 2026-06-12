"""Workers, tested in isolation: the SQL worker's safety and self-correction
against a tiny real database, and the doc worker's BM25 ranking over the real
policy corpus. No API key, no network."""

import os
import sqlite3
import tempfile

from app import db
from app.llm import ScriptedLLM
from app.workers import DocWorker, SqlWorker


def _temp_db() -> str:
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.executescript("CREATE TABLE items (id INTEGER PRIMARY KEY, price REAL);")
    conn.executemany("INSERT INTO items VALUES (?,?)", [(1, 10.0), (2, 20.0), (3, 30.0)])
    conn.commit()
    conn.close()
    return path


def _sql_worker(llm):
    return SqlWorker(db.connect(_temp_db()), llm, max_retries=2)


def test_sql_worker_first_try():
    llm = ScriptedLLM(sqls=["SELECT COUNT(*) AS n FROM items"])
    ev = _sql_worker(llm).run("count items", marker="sql-1")
    assert ev.ok
    assert "3" in ev.content
    assert ev.marker == "sql-1"


def test_sql_worker_self_corrects():
    llm = ScriptedLLM(sqls=["SELECT nope FROM items", "SELECT SUM(price) FROM items"])
    ev = _sql_worker(llm).run("total price", marker="sql-1")
    assert ev.ok
    assert len(ev.attempts) == 2
    # The second call must have seen the first failure.
    assert llm.sql_errors_seen[1] is not None


def test_sql_worker_blocks_writes_and_recovers():
    llm = ScriptedLLM(sqls=["DELETE FROM items", "SELECT MAX(price) FROM items"])
    ev = _sql_worker(llm).run("most expensive", marker="sql-1")
    assert ev.ok
    assert "30.0" in ev.content


def test_sql_worker_gives_up_honestly():
    llm = ScriptedLLM(sqls=["SELECT a FROM items", "SELECT b FROM items", "SELECT c FROM items"])
    ev = _sql_worker(llm).run("impossible", marker="sql-1")
    assert ev.ok is False
    assert ev.error


def test_doc_worker_finds_the_right_policy():
    worker = DocWorker()
    ev = worker.run("free shipping minimum order threshold", marker="docs")
    assert ev.ok
    assert "shipping-policy" in ev.content
    assert "$75.00" in ev.content


def test_doc_worker_vip_threshold():
    worker = DocWorker()
    ev = worker.run("VIP customer lifetime spend threshold", marker="docs")
    assert ev.ok
    assert "vip-program" in ev.content
    assert "$2,000.00" in ev.content


def test_doc_worker_no_match_is_honest():
    worker = DocWorker()
    ev = worker.run("zzz qqq xxyzzy", marker="docs")
    assert ev.ok is False


if __name__ == "__main__":
    import sys
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print("ok", fn.__name__)
    print(f"\n{len(fns)} passed")
    sys.exit(0)
