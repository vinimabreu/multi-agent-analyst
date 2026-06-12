"""Database access, opened read-only and bounded by a timeout.

The connection is opened with mode=ro via a file: URI, so even a query that
slipped past the validator physically cannot write: SQLite rejects it at the
engine level. A progress-handler watchdog aborts queries that exceed their
wall-clock budget (a read-only query cannot corrupt data, but a bad cartesian
join can still hang the process)."""

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


class QueryError(Exception):
    """Raised when a query fails to execute or exceeds its time budget."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]


def connect(db_path: str) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.exists():
        raise QueryError(f"database not found at {db_path}. Run: python data/generate.py")
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def run_query(conn: sqlite3.Connection, sql: str, timeout_s: float) -> QueryResult:
    deadline = time.monotonic() + timeout_s

    def _watchdog() -> int:
        return 1 if time.monotonic() > deadline else 0

    conn.set_progress_handler(_watchdog, 1000)
    try:
        cur = conn.execute(sql)
        columns = [d[0] for d in cur.description] if cur.description else []
        return QueryResult(columns=columns, rows=cur.fetchall())
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc).lower():
            raise QueryError(f"query exceeded the {timeout_s:.0f}s time limit") from exc
        raise QueryError(str(exc)) from exc
    except sqlite3.Error as exc:
        raise QueryError(str(exc)) from exc
    finally:
        conn.set_progress_handler(None, 0)


def describe_schema(conn: sqlite3.Connection, sample_rows: int = 3) -> str:
    """Render every table's CREATE statement plus a few sample rows.

    The schema is read from the live database, never hardcoded, so the same
    worker runs against any SQLite file. Sample rows show the model real value
    shapes (date format, the set of status strings) that column types alone
    do not convey.
    """
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
    if not tables:
        return "(the database has no tables)"
    blocks = []
    for table in tables:
        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()[0]
        block = f"{ddl.strip()};"
        cur = conn.execute(f'SELECT * FROM "{table}" LIMIT {sample_rows}')
        cols = [d[0] for d in cur.description]
        lines = [", ".join(f"{c}={v}" for c, v in zip(cols, row)) for row in cur.fetchall()]
        if lines:
            block += "\n-- sample rows:\n" + "\n".join(f"--   {l}" for l in lines)
        blocks.append(block)
    return "\n\n".join(blocks)
