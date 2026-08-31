"""Write scores back into the scoring workbook, in place.

Two things are written:

  * the integer score into the matching metric column of the memo's own row,
    or ``SKIPPED`` when the screener found no usable signal for that metric
  * one row per (memo, metric) on a detail sheet carrying the rationale,
    evidence and confidence the score columns have no room for

The detail sheet is rebuilt on every write; the score columns are only touched
for the rows actually processed, so a partial run leaves the rest untouched.

Concurrency: this module is the workbook's single writer. Callers must invoke
it from one thread only -- ``score_excel.py`` does all its writing on the main
thread while worker threads only produce results. Against *other processes*
(a second run, or Excel holding the file open) writes never block indefinitely:
``workbook_lock`` fails fast rather than waiting, and saves retry a bounded
number of times before giving up. Saves go to a temp file and are swapped in
with an atomic replace, so an interrupted write cannot truncate the workbook.
"""

from __future__ import annotations

import csv
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

DETAIL_SHEET_NAME = "agent_scores_detail"
SKIPPED_MARKER = "SKIPPED"

# A locked workbook (usually Excel) is retried briefly, never waited on forever.
SAVE_ATTEMPTS = 4
SAVE_BACKOFF_SECONDS = 1.5

DETAIL_HEADERS = [
    "run_time",
    "sheet_row",
    "id",
    "issuerid",
    "commentary_type",
    "credit_name",
    "metric",
    "status",
    "score",
    "rationale",
    "evidence",
    "confidence",
]

# Excel rejects cell text longer than this.
_MAX_CELL_CHARS = 32767


@dataclass
class MetricOutcome:
    """One agent's verdict on one memo."""

    sheet_row: int
    record_id: str
    issuer_id: str
    commentary_type: str
    metric: str
    status: str  # "scored", "skipped", or "error"
    credit_name: str = ""
    score: int | None = None
    rationale: str = ""
    evidence: str = ""
    confidence: str = ""


def _clip(value: str) -> str:
    return value if len(value) <= _MAX_CELL_CHARS else value[: _MAX_CELL_CHARS - 1] + "\u2026"


def _detail_row(outcome: MetricOutcome, when: str) -> list:
    return [
        when,
        outcome.sheet_row,
        outcome.record_id,
        outcome.issuer_id,
        outcome.commentary_type,
        outcome.credit_name,
        outcome.metric,
        outcome.status,
        outcome.score,
        _clip(outcome.rationale),
        _clip(outcome.evidence),
        outcome.confidence,
    ]


def append_progress(
    csv_path: Path | str,
    outcomes: list[MetricOutcome],
    *,
    run_time: datetime | None = None,
) -> Path:
    """Append outcomes to a CSV as they are produced.

    Rewriting the whole workbook costs ~0.8s, far too slow to do after every
    agent call, so durable per-result progress lands here instead and the
    workbook is flushed periodically.
    """
    path = Path(csv_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists() or path.stat().st_size == 0
    when = (run_time or datetime.now(timezone.utc)).isoformat()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow(DETAIL_HEADERS)
        for outcome in outcomes:
            writer.writerow(_detail_row(outcome, when))
    return path


@contextmanager
def workbook_lock(workbook_path: Path | str):
    """Claim exclusive write ownership of a workbook for this process.

    Acquisition is non-blocking by design: a second run fails immediately with
    a clear message instead of queuing behind the first and appearing hung.
    """
    path = Path(workbook_path)
    lock_path = path.with_name(path.name + ".lock")
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise RuntimeError(
            f"another run already holds the write lock for {path.name}. If no "
            f"other run is active, delete the stale lock file: {lock_path}"
        ) from None
    try:
        os.write(fd, str(os.getpid()).encode("ascii"))
        os.close(fd)
        yield
    finally:
        try:
            os.unlink(lock_path)
        except OSError:
            pass


def _save_atomically(wb, path: Path) -> None:
    """Save to a sibling temp file, then swap it in with an atomic replace."""
    tmp = path.with_name(f".{path.stem}.{os.getpid()}.tmp{path.suffix}")
    try:
        wb.save(tmp)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def write_results(
    workbook_path: Path | str,
    outcomes: list[MetricOutcome],
    *,
    sheet: str | None = None,
    detail_sheet: str = DETAIL_SHEET_NAME,
    run_time: datetime | None = None,
) -> Path:
    """Write ``outcomes`` into the workbook and save it in place.

    Retries a locked file a bounded number of times, then raises so the caller
    can fall back to the progress CSV.
    """
    last: PermissionError | None = None
    for attempt in range(1, SAVE_ATTEMPTS + 1):
        try:
            return _write_once(
                workbook_path,
                outcomes,
                sheet=sheet,
                detail_sheet=detail_sheet,
                run_time=run_time,
            )
        except PermissionError as exc:
            last = exc
            if attempt < SAVE_ATTEMPTS:
                time.sleep(SAVE_BACKOFF_SECONDS * attempt)
    raise last  # type: ignore[misc]


def _write_once(
    workbook_path: Path | str,
    outcomes: list[MetricOutcome],
    *,
    sheet: str | None = None,
    detail_sheet: str = DETAIL_SHEET_NAME,
    run_time: datetime | None = None,
) -> Path:
    path = Path(workbook_path)
    wb = openpyxl.load_workbook(path)
    try:
        ws = wb[sheet] if sheet else wb.worksheets[0]
        headers = [
            str(c.value).strip() if c.value is not None else ""
            for c in next(ws.iter_rows(min_row=1, max_row=1))
        ]
        column_of = {h: i + 1 for i, h in enumerate(headers) if h}

        unknown = sorted({o.metric for o in outcomes if o.metric not in column_of})
        if unknown:
            raise KeyError(
                f"No column in sheet '{ws.title}' for metric(s): {', '.join(unknown)}"
            )

        for outcome in outcomes:
            cell = ws.cell(row=outcome.sheet_row, column=column_of[outcome.metric])
            if outcome.status == "scored" and outcome.score is not None:
                cell.value = outcome.score
            elif outcome.status == "skipped":
                cell.value = SKIPPED_MARKER
            else:
                cell.value = f"ERROR: {outcome.rationale}"[:255]

        if detail_sheet in wb.sheetnames:
            del wb[detail_sheet]
        detail = wb.create_sheet(detail_sheet)
        detail.append(DETAIL_HEADERS)
        when = (run_time or datetime.now(timezone.utc)).isoformat()
        for o in outcomes:
            detail.append(_detail_row(o, when))
        detail.freeze_panes = "A2"

        _save_atomically(wb, path)
        return path
    finally:
        wb.close()
