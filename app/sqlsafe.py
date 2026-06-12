"""Safety gate for the SQL worker. Nothing reaches the database until it
passes here, and the connection behind it is read-only anyway (db.py), so this
is the friendly first line of a two-layer defence: it gives the agent a clear
rejection reason it can use to rewrite the query."""

import re
from dataclasses import dataclass

# Write/DDL statements, matched as whole words so a column named "updated_at"
# or "deleted_flag" does not trip the rule.
FORBIDDEN = [
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "REPLACE",
    "TRUNCATE", "ATTACH", "DETACH", "PRAGMA", "VACUUM", "REINDEX",
    "GRANT", "REVOKE", "COMMIT", "ROLLBACK", "SAVEPOINT", "BEGIN",
]


@dataclass
class Verdict:
    ok: bool
    reason: str = ""


def validate(sql: str) -> Verdict:
    """Allow a single read-only SELECT/WITH statement, nothing else."""
    cleaned = _strip_comments(sql).strip()
    if not cleaned:
        return Verdict(False, "the query is empty")
    body = cleaned.rstrip(";").strip()
    if ";" in body:
        return Verdict(False, "only a single statement is allowed")
    first = re.match(r"[A-Za-z]+", body)
    if not first or first.group(0).upper() not in ("SELECT", "WITH"):
        return Verdict(False, "only SELECT queries are allowed (read-only)")
    upper = body.upper()
    for keyword in FORBIDDEN:
        if re.search(rf"\b{keyword}\b", upper):
            return Verdict(False, f"the keyword {keyword} is not allowed (read-only access)")
    return Verdict(True)


def ensure_limit(sql: str, max_rows: int) -> str:
    """Append a row cap when the query has no LIMIT of its own."""
    body = sql.rstrip().rstrip(";").rstrip()
    if re.search(r"\bLIMIT\b", body, re.IGNORECASE):
        return body
    return f"{body}\nLIMIT {max_rows}"


def _strip_comments(sql: str) -> str:
    """Drop -- and /* */ comments: the classic place to hide a second statement."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", sql)
