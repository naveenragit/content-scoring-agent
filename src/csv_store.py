"""Persist scores to a CSV "table".

Each row records the agent that produced the score, the run timestamp, the
"Credit Name" the document concerns, and the integer score. A header is written
the first time a file is created. This stands in for a real database table for
now.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

FIELDNAMES = [
    "run_time",
    "agent_name",
    "credit_name",
    "score",
    "source_file",
    "rationale",
    "evidence",
    "confidence",
]


def default_csv_path() -> Path:
    """Default output: ``out/scores.csv`` in the project folder (rows accumulate)."""
    project_root = Path(__file__).resolve().parent.parent
    return project_root / "out" / "scores.csv"


def append_score(
    *,
    agent_name: str,
    credit_name: str,
    score: int,
    source_file: str | Path = "",
    rationale: str = "",
    evidence: str = "",
    confidence: str = "",
    csv_path: Path | str | None = None,
    run_time: datetime | None = None,
) -> Path:
    """Append one scored row to the CSV, creating it (with header) if needed.

    Returns the path written to.
    """
    path = Path(csv_path) if csv_path is not None else default_csv_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    when = (run_time or datetime.now(timezone.utc)).isoformat()

    is_new = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if is_new:
            writer.writeheader()
        writer.writerow(
            {
                "run_time": when,
                "agent_name": agent_name,
                "credit_name": credit_name,
                "score": score,
                "source_file": str(source_file),
                "rationale": rationale,
                "evidence": evidence,
                "confidence": confidence,
            }
        )
    return path
