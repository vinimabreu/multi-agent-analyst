"""Command-line entry point for the analyst crew.

Examples:
    python main.py "How many May orders qualified for free shipping under our policy?"
    python main.py --verbose "What does VIP status require, and how many customers have it?"
    python main.py                      # interactive mode

Needs an Anthropic API key in the environment:
    export ANTHROPIC_API_KEY=sk-ant-...
"""

import argparse
import os
import sys

from app import config, db
from app.crew import Answer, Crew
from app.llm import ClaudeLLM
from app.workers import DocWorker, SqlWorker


def build_crew() -> Crew:
    llm = ClaudeLLM()
    conn = db.connect(config.DB_PATH)
    return Crew(llm, SqlWorker(conn, llm), DocWorker())


def render(answer: Answer, verbose: bool) -> None:
    if verbose:
        t = answer.trace
        print("\n--- plan ---")
        print(f"reasoning: {t.plan_reasoning}")
        for s in t.steps:
            print(f"  [{s.worker}] {s.subtask}")
        print("--- evidence ---")
        for e in t.evidence:
            status = "ok" if e.ok else f"FAILED: {e.error}"
            print(f"  [{e.marker}] {status}")
            for line in e.content.splitlines():
                print(f"      {line}")
        print(f"--- verifier ---\n  {t.verifier}")
        print("--- answer ---\n")
    print(answer.text)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Ask a multi-agent crew questions that span a database and policy documents.")
    parser.add_argument("question", nargs="?", help="the question; omit for interactive mode")
    parser.add_argument("--verbose", action="store_true",
                        help="show the plan, every worker's evidence, and the verifier verdict")
    args = parser.parse_args()

    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("error: set ANTHROPIC_API_KEY to run the crew "
              "(the workers and orchestration have tests that need no key).", file=sys.stderr)
        return 2

    try:
        crew = build_crew()
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.question:
        render(crew.ask(args.question), args.verbose)
        return 0

    print("Ask the analyst crew a question (empty line or Ctrl-D to quit).")
    while True:
        try:
            question = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not question:
            break
        render(crew.ask(question), args.verbose)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
