"""The only module that talks to Claude.

One model plays four roles in this crew: planner, SQL writer, verifier and
synthesizer. What changes between agents is the system prompt and the evidence
they see, not the weights. Keeping all four behind one interface means:

  * the orchestrator depends on the interface, not on Anthropic, so the whole
    crew runs in tests against a ScriptedLLM with no key and no network;
  * swapping the model, or giving each role a different model, touches this
    file only.
"""

import json
import re
from typing import Protocol

from . import config

PLANNER_SYSTEM = (
    "You are the planner of an analyst crew. You receive a business question "
    "and decide which workers to use:\n"
    "- sql: queries the company SQLite database (orders, customers, products, "
    "order items)\n"
    "- docs: searches company policy documents (shipping, refunds, VIP "
    "program, support SLAs, vendor terms)\n"
    "Decompose the question into one subtask per worker. Use only the workers "
    "you need. Reply with JSON only, in this shape:\n"
    '{"steps": [{"worker": "sql"|"docs", "subtask": "..."}], '
    '"reasoning": "one short sentence"}'
)

SQL_SYSTEM = (
    "You translate a subtask into a single SQLite SELECT query. Rules: "
    "read-only, one statement, use only tables and columns from the schema "
    "you are given, prefer explicit JOINs and clear aliases. Return ONLY the "
    "SQL, no prose, no markdown fences."
)

VERIFIER_SYSTEM = (
    "You are the verifier of an analyst crew. You receive a question and the "
    "evidence collected by workers (SQL results, policy passages). Decide "
    "whether the evidence is sufficient and consistent enough to answer. "
    "Numbers must come from the SQL evidence; business rules must come from "
    "the policy passages. Reply with JSON only:\n"
    '{"sufficient": true|false, "issues": ["..."], '
    '"missing": "what is missing, empty string if nothing"}'
)

SYNTH_SYSTEM = (
    "You write the final answer for a business question using ONLY the "
    "evidence provided. Cite where each fact came from using the markers "
    "given with the evidence, like [sql-1] or [shipping-policy]. State the "
    "concrete numbers. Two short paragraphs maximum. Never invent a value "
    "that is not in the evidence."
)


class LLM(Protocol):
    """The minimal surface the crew needs from a model."""

    def plan(self, question: str) -> dict: ...

    def write_sql(self, subtask: str, schema: str, prior_error: str | None) -> str: ...

    def verify(self, question: str, evidence: str) -> dict: ...

    def synthesize(self, question: str, evidence: str) -> str: ...


class ClaudeLLM:
    """Real implementation backed by the Anthropic API."""

    def __init__(self, model: str | None = None):
        from anthropic import Anthropic  # lazy: tests load without the SDK

        self._client = Anthropic()
        self._model = model or config.ANTHROPIC_MODEL

    def plan(self, question: str) -> dict:
        text = self._complete(PLANNER_SYSTEM, f"Question: {question}", 500)
        return extract_json(text)

    def write_sql(self, subtask: str, schema: str, prior_error: str | None) -> str:
        prompt = f"Schema:\n{schema}\n\nSubtask: {subtask}"
        if prior_error:
            prompt += (
                f"\n\nYour previous attempt failed with this error:\n{prior_error}\n"
                "Write a corrected query."
            )
        return extract_sql(self._complete(SQL_SYSTEM, prompt, 600))

    def verify(self, question: str, evidence: str) -> dict:
        prompt = f"Question: {question}\n\nEvidence:\n{evidence}"
        return extract_json(self._complete(VERIFIER_SYSTEM, prompt, 500))

    def synthesize(self, question: str, evidence: str) -> str:
        prompt = f"Question: {question}\n\nEvidence:\n{evidence}"
        return self._complete(SYNTH_SYSTEM, prompt, 600).strip()

    def _complete(self, system: str, prompt: str, max_tokens: int) -> str:
        message = self._client.messages.create(
            model=self._model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return message.content[0].text


def extract_json(text: str) -> dict:
    """Parse the JSON object out of a model response, fences or not.

    The prompts ask for bare JSON, but a stray ```json fence or a prose
    preamble should never crash the crew, so we find the outermost object
    defensively and fail with a clear error if there is none.
    """
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
    if fenced:
        text = fenced.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"no JSON object in model response: {text[:120]!r}")
    return json.loads(text[start : end + 1])


def extract_sql(text: str) -> str:
    """Pull SQL out of a model response, stripping an optional code fence."""
    fenced = re.search(r"```(?:sql)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    return (fenced.group(1) if fenced else text).strip()


class ScriptedLLM:
    """Test double: returns pre-set outputs for each role, in order.

    Lets a test script the entire crew run (plan, SQL attempts, verifier
    verdicts, final answer) and assert the orchestration deterministically,
    with no API key and no network.
    """

    def __init__(self, plan: dict | None = None, sqls: list[str] | None = None,
                 verdicts: list[dict] | None = None, answer: str = "(scripted answer)"):
        self._plan = plan or {"steps": [], "reasoning": ""}
        self._sqls = list(sqls or [])
        self._verdicts = list(verdicts or [])
        self._answer = answer
        self.sql_errors_seen: list[str | None] = []
        self.sql_subtasks_seen: list[str] = []   # lets tests assert the context

    def plan(self, question: str) -> dict:
        return self._plan

    def write_sql(self, subtask: str, schema: str, prior_error: str | None) -> str:
        self.sql_errors_seen.append(prior_error)
        self.sql_subtasks_seen.append(subtask)
        if not self._sqls:
            raise AssertionError("ScriptedLLM ran out of scripted SQL")
        return self._sqls.pop(0)

    def verify(self, question: str, evidence: str) -> dict:
        if self._verdicts:
            return self._verdicts.pop(0)
        return {"sufficient": True, "issues": [], "missing": ""}

    def synthesize(self, question: str, evidence: str) -> str:
        return self._answer
