"""Central settings. No secrets in code: the API key comes from the environment."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The model behind the planner, the workers and the verifier. One model, four
# different jobs: what changes between agents is the prompt and the tools, not
# the weights. Override with ANTHROPIC_MODEL.
ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")

# The synthetic company that the crew analyzes.
DB_PATH = os.environ.get("ANALYST_DB", str(ROOT / "data" / "company.db"))
DOCS_DIR = os.environ.get("ANALYST_DOCS", str(ROOT / "data" / "docs"))

# SQL worker limits (same defence-in-depth as a standalone SQL agent).
MAX_SQL_RETRIES = int(os.environ.get("ANALYST_MAX_SQL_RETRIES", "3"))
MAX_ROWS = int(os.environ.get("ANALYST_MAX_ROWS", "500"))
QUERY_TIMEOUT_S = float(os.environ.get("ANALYST_QUERY_TIMEOUT_S", "5.0"))

# Doc worker: how many passages each retrieval returns.
DOC_TOP_K = int(os.environ.get("ANALYST_DOC_TOP_K", "3"))
