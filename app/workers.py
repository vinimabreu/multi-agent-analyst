"""The two workers of the crew.

Each worker takes a subtask from the planner and returns Evidence: a payload
plus a citation marker the synthesizer can reference ([sql-1], [refund-policy]).
Workers do not talk to each other and do not see the final answer; they only
gather evidence. That separation is what makes the crew testable piece by
piece.

SqlWorker is a compact text-to-SQL agent with the full safety treatment:
validator, read-only connection, LIMIT injection, timeout, and a bounded
self-correction loop that feeds SQLite errors back to the model.

DocWorker is deliberately not an LLM: it is BM25 ranking in pure Python over
the policy documents, split by paragraph. Retrieval does not need a model; it
needs to be fast, deterministic and explainable. The model only interprets
the retrieved passages later.
"""

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import config, db, sqlsafe
from .llm import LLM


@dataclass
class Evidence:
    marker: str          # citation tag, e.g. "sql-1" or "shipping-policy"
    kind: str            # "sql" | "docs"
    subtask: str
    content: str         # what the synthesizer/verifier reads
    ok: bool = True
    error: str | None = None
    attempts: list[str] = field(default_factory=list)   # sql tries, for the trace


class SqlWorker:
    def __init__(self, conn, llm: LLM,
                 max_retries: int = config.MAX_SQL_RETRIES,
                 max_rows: int = config.MAX_ROWS,
                 timeout_s: float = config.QUERY_TIMEOUT_S):
        self._conn = conn
        self._schema = db.describe_schema(conn)
        self._llm = llm
        self._max_retries = max_retries
        self._max_rows = max_rows
        self._timeout_s = timeout_s

    def run(self, subtask: str, marker: str, context: str = "") -> Evidence:
        """Run one subtask. `context` carries evidence from other workers (policy
        passages, verifier feedback), because a query like "count orders above
        the free-shipping threshold" is only writable when the model can SEE
        the threshold. Workers stay independent; the orchestrator decides what
        context each one gets."""
        ev = Evidence(marker=marker, kind="sql", subtask=subtask, content="", ok=False)
        prompt_subtask = subtask + (f"\n\n{context}" if context else "")
        prior_error: str | None = None
        for _ in range(self._max_retries + 1):
            raw = self._llm.write_sql(prompt_subtask, self._schema, prior_error)
            verdict = sqlsafe.validate(raw)
            if not verdict.ok:
                ev.attempts.append(raw)
                prior_error = f"rejected by the safety check: {verdict.reason}"
                continue
            sql = sqlsafe.ensure_limit(raw, self._max_rows)
            ev.attempts.append(sql)
            try:
                result = db.run_query(self._conn, sql, self._timeout_s)
            except db.QueryError as exc:
                prior_error = str(exc)
                continue
            ev.ok = True
            ev.content = f"SQL:\n{sql}\n\nResult:\n" + _render(result.columns, result.rows)
            return ev
        ev.error = prior_error
        ev.content = f"(sql worker failed after {len(ev.attempts)} attempts: {prior_error})"
        return ev


def _render(columns: list[str], rows: list[tuple], limit: int = 25) -> str:
    if not columns:
        return "(no columns)"
    head = " | ".join(columns)
    lines = [head, "-" * len(head)]
    for row in rows[:limit]:
        lines.append(" | ".join("NULL" if v is None else str(v) for v in row))
    if len(rows) > limit:
        lines.append(f"... ({len(rows) - limit} more rows)")
    return "\n".join(lines)


# --- the document worker -----------------------------------------------------

_WORD = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> list[str]:
    return _WORD.findall(text.lower())


@dataclass
class Passage:
    doc: str       # document stem, doubles as the citation marker
    text: str


class DocWorker:
    """BM25 over policy documents, split by paragraph. Pure Python, no model,
    no key: retrieval is deterministic and the ranking is explainable."""

    K1 = 1.5
    B = 0.75

    def __init__(self, docs_dir: str = config.DOCS_DIR, top_k: int = config.DOC_TOP_K):
        self._top_k = top_k
        self._passages: list[Passage] = []
        for path in sorted(Path(docs_dir).glob("*.md")):
            for para in path.read_text(encoding="utf-8").split("\n\n"):
                para = para.strip()
                if para:
                    self._passages.append(Passage(doc=path.stem, text=para))
        if not self._passages:
            raise ValueError(f"no .md documents found in {docs_dir}")

        # Standard BM25 statistics, computed once.
        self._doc_tokens = [_tokens(p.text) for p in self._passages]
        self._avg_len = sum(len(t) for t in self._doc_tokens) / len(self._doc_tokens)
        self._df: dict[str, int] = {}
        for toks in self._doc_tokens:
            for term in set(toks):
                self._df[term] = self._df.get(term, 0) + 1
        self._n = len(self._passages)

    def search(self, query: str) -> list[tuple[Passage, float]]:
        q_terms = _tokens(query)
        scores = []
        for toks, passage in zip(self._doc_tokens, self._passages):
            score = 0.0
            length = len(toks)
            for term in q_terms:
                tf = toks.count(term)
                if tf == 0:
                    continue
                idf = math.log(1 + (self._n - self._df[term] + 0.5) / (self._df[term] + 0.5))
                score += idf * (tf * (self.K1 + 1)) / (
                    tf + self.K1 * (1 - self.B + self.B * length / self._avg_len))
            if score > 0:
                scores.append((passage, score))
        scores.sort(key=lambda x: -x[1])
        return scores[: self._top_k]

    def run(self, subtask: str, marker: str) -> Evidence:
        hits = self.search(subtask)
        if not hits:
            return Evidence(marker=marker, kind="docs", subtask=subtask, ok=False,
                            error="no matching passages",
                            content="(no policy passage matched the subtask)")
        parts = [f"[{p.doc}] {p.text}" for p, _ in hits]
        return Evidence(marker=marker, kind="docs", subtask=subtask,
                        content="\n\n".join(parts))
