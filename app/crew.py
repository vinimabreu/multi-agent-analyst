"""The orchestrator: plan -> gather -> verify -> retry or answer or refuse.

This is the file that makes it a *crew* instead of one prompt:

  1. The planner decomposes the question into subtasks and picks workers.
     The plan is validated in code (unknown workers dropped, an empty plan is
     an honest failure) because a model's routing is a suggestion, not a
     guarantee.
  2. Doc subtasks run FIRST, and their evidence is handed to the SQL worker
     as context. A query like "count orders above the free-shipping
     threshold" is only writable when the model can see the threshold. The
     first live run proved this the hard way: without the policy in front of
     it, the SQL worker guessed a $50 threshold and the verifier had to kill
     an otherwise plausible answer.
  3. The verifier reads ALL the evidence against the question. If it finds
     the evidence insufficient or inconsistent, its objections are fed back
     and the SQL work is redone once with that feedback in context: the same
     self-correction loop the SQL worker runs against database errors,
     lifted one level up.
  4. Still insufficient after the retry? The crew refuses, plainly, stating
     what is missing, instead of synthesizing confident prose over a gap.
  5. Only a verified evidence set reaches the synthesizer, which writes the
     answer citing the evidence markers, so every number and rule in the
     final text is traceable.

Every round is recorded in the Trace, so a --verbose run shows the whole
conversation between the parts, including the attempt the verifier rejected.
"""

from dataclasses import dataclass, field

from .llm import LLM
from .workers import DocWorker, Evidence, SqlWorker

VALID_WORKERS = ("sql", "docs")


@dataclass
class Step:
    worker: str
    subtask: str


@dataclass
class Round:
    evidence: list[Evidence] = field(default_factory=list)
    verifier: dict = field(default_factory=dict)


@dataclass
class Trace:
    plan_reasoning: str = ""
    steps: list[Step] = field(default_factory=list)
    rounds: list[Round] = field(default_factory=list)

    @property
    def evidence(self) -> list[Evidence]:
        """The evidence of the last round (what the final answer used)."""
        return self.rounds[-1].evidence if self.rounds else []

    @property
    def verifier(self) -> dict:
        return self.rounds[-1].verifier if self.rounds else {}


@dataclass
class Answer:
    question: str
    succeeded: bool
    text: str
    trace: Trace


class Crew:
    def __init__(self, llm: LLM, sql_worker: SqlWorker, doc_worker: DocWorker,
                 max_rounds: int = 2):
        self._llm = llm
        self._sql = sql_worker
        self._docs = doc_worker
        self._max_rounds = max_rounds

    def ask(self, question: str) -> Answer:
        trace = Trace()

        # 1. Plan, then validate the plan in code.
        raw_plan = self._llm.plan(question)
        trace.plan_reasoning = str(raw_plan.get("reasoning", ""))
        for item in raw_plan.get("steps", []):
            worker = str(item.get("worker", "")).lower().strip()
            subtask = str(item.get("subtask", "")).strip()
            if worker in VALID_WORKERS and subtask:
                trace.steps.append(Step(worker=worker, subtask=subtask))
        if not trace.steps:
            return Answer(question, False,
                          "I could not map this question to the data I have "
                          "(company database and policy documents).", trace)

        doc_steps = [s for s in trace.steps if s.worker == "docs"]
        sql_steps = [s for s in trace.steps if s.worker == "sql"]

        # 2. Docs first: policy passages become context for the SQL worker.
        doc_evidence = [self._docs.run(s.subtask, marker="docs") for s in doc_steps]
        doc_context = "\n\n".join(
            f"Relevant policy evidence:\n{e.content}" for e in doc_evidence if e.ok)

        # 3. Gather -> verify, with one feedback round: the verifier's
        #    objections are handed to the SQL worker and the queries are redone.
        feedback = ""
        for _ in range(self._max_rounds):
            sql_evidence = []
            for n, step in enumerate(sql_steps, start=1):
                context = doc_context
                if feedback:
                    context += ("\n\nA verifier rejected the previous attempt "
                                f"for these reasons, address them:\n{feedback}")
                sql_evidence.append(self._sql.run(step.subtask, f"sql-{n}", context))

            rnd = Round(evidence=doc_evidence + sql_evidence)
            trace.rounds.append(rnd)
            evidence_text = "\n\n".join(
                f"[{e.marker}] (subtask: {e.subtask})\n{e.content}" for e in rnd.evidence)

            rnd.verifier = self._llm.verify(question, evidence_text)
            if rnd.verifier.get("sufficient", False):
                text = self._llm.synthesize(question, evidence_text)
                return Answer(question, True, text, trace)

            issues = [str(i) for i in rnd.verifier.get("issues", [])]
            missing = str(rnd.verifier.get("missing", "")).strip()
            feedback = "; ".join(issues) or missing
            if not sql_steps:
                break  # nothing to redo: docs retrieval is deterministic

        # 4. Honest refusal, stating what is missing.
        last = trace.verifier
        detail = (str(last.get("missing", "")).strip()
                  or "; ".join(str(i) for i in last.get("issues", []))
                  or "the evidence was insufficient")
        return Answer(question, False,
                      f"I cannot answer this reliably. What is missing: {detail}", trace)
