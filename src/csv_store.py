"""Persist scores to a CSV "table", plus helpers shared by every CSV writer.

Each row records the agent that produced the score, the run timestamp, the
source file, and the integer score -- empty when the text held no signal for
the metric. A header is written the first time a file is created. This stands
in for a real database table for now.
"""

from __future__ import annotations

import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

FIELDNAMES = [
    "run_time",
    "agent_name",
    "score",
    "source_file",
    "rationale",
    "evidence",
    "confidence",
]

# Leading characters that make Excel treat a cell as a formula.
_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")


def excel_safe(value):
    """Stop text that quotes untrusted input from opening as a live formula."""
    if isinstance(value, str) and value.startswith(_FORMULA_LEAD):
        return "'" + value
    return value


def needs_header(path: Path, headers: list[str]) -> bool:
    """Whether to write a header, rotating a file that predates the schema.

    Appending today's columns under yesterday's header would silently misalign
    every field, so an out-of-date file is moved aside instead.
    """
    if not path.exists() or path.stat().st_size == 0:
        return True
    with path.open(newline="", encoding="utf-8") as f:
        existing = next(csv.reader(f), [])
    if existing == headers:
        return False
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    rotated = path.with_name(f"{path.stem}.{stamp}.old{path.suffix}")
    path.rename(rotated)
    print(
        f"note: {path.name} used an older column set; moved it to {rotated.name}",
        file=sys.stderr,
    )
    return True


def default_csv_path() -> Path:
    """Default output: ``out/scores.csv`` in the project folder (rows accumulate)."""
    project_root = Path(__file__).resolve().parent.parent
    return project_root / "out" / "scores.csv"


def append_score(
    *,
    agent_name: str,
    score: int | None,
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

    write_header = needs_header(path, FIELDNAMES)
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if write_header:
            writer.writeheader()
        row = {
            "run_time": when,
            "agent_name": agent_name,
            "score": score,
            "source_file": str(source_file),
            "rationale": rationale,
            "evidence": evidence,
            "confidence": confidence,
        }
        writer.writerow({k: excel_safe(v) for k, v in row.items()})
    return path
