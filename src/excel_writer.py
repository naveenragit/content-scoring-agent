"""Write scores back into the scoring workbook, in place.

Two things are written:

  * the integer score into the matching metric column of the memo's own row,
    or a short marker (``SKIPPED`` / ``ERROR``) when no score was produced
  * one row per (memo, metric) on a detail sheet carrying the rationale,
    evidence and confidence the score columns have no room for

Only the outcomes handed to each call are written, so checkpointing stays
linear: the detail sheet is reset once at the start of a run and appended to
thereafter. Rows the run never touched are left exactly as they were.

Concurrency: this module is the workbook's single writer. Callers must invoke
it from one thread only -- ``score_excel.py`` does all its writing on the main
thread while worker threads only produce results. Against *other processes*
writes never block indefinitely: ``workbook_lock`` takes an OS-level exclusive
lock and fails fast rather than waiting, and saves retry a bounded number of
times before giving up. Saves go to a temp file and are swapped in with an
atomic replace, so an interrupted write cannot truncate the workbook.
"""

from __future__ import annotations

import csv
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import openpyxl

DETAIL_SHEET_NAME = "agent_scores_detail"
SKIPPED_MARKER = "SKIPPED"
ERROR_MARKER = "ERROR"

# A locked workbook (usually Excel) is retried briefly, never waited on forever.
SAVE_ATTEMPTS = 4
SAVE_BACKOFF_SECONDS = 1.5

DETAIL_HEADERS = [
    "run_id",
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


class SourceRow(Protocol):
    """The subset of a memo row an outcome needs to identify itself."""

    sheet_row: int
    record_id: str
    issuer_id: str
    commentary_type: str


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

    @classmethod
    def for_row(
        cls,
        row: SourceRow,
        metric: str,
        *,
        status: str,
        credit_name: str = "",
        score: int | None = None,
        rationale: str = "",
        evidence: str = "",
        confidence: str = "",
    ) -> MetricOutcome:
        """Build an outcome, copying the identifying fields off ``row``."""
        return cls(
            sheet_row=row.sheet_row,
            record_id=row.record_id,
            issuer_id=row.issuer_id,
            commentary_type=row.commentary_type,
            metric=metric,
            status=status,
            credit_name=credit_name,
            score=score,
            rationale=rationale,
            evidence=evidence,
            confidence=confidence,
        )


def _clip(value: str) -> str:
    return value if len(value) <= _MAX_CELL_CHARS else value[: _MAX_CELL_CHARS - 1] + "\u2026"


def _detail_row(outcome: MetricOutcome, run_id: str, when: str) -> list:
    return [
        run_id,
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


# Paths whose header has been checked against DETAIL_HEADERS this process.
_schema_checked: set[Path] = set()


def _needs_header(path: Path) -> bool:
    """Whether to write a header, rotating a file that predates the schema.

    Appending today's columns under yesterday's header would silently misalign
    every field, so an out-of-date file is moved aside instead.
    """
    if not path.exists() or path.stat().st_size == 0:
        return True
    with path.open(newline="", encoding="utf-8") as f:
        existing = next(csv.reader(f), [])
    if existing == DETAIL_HEADERS:
        return False
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    rotated = path.with_name(f"{path.stem}.{stamp}.old{path.suffix}")
    path.rename(rotated)
    print(
        f"note: {path.name} used an older column set; moved it to {rotated.name}",
        file=sys.stderr,
    )
    return True


def append_progress(
    csv_path: Path | str,
    outcomes: list[MetricOutcome],
    *,
    run_id: str,
    run_time: datetime,
) -> Path:
    """Append outcomes to a CSV as they are produced.

    Rewriting the whole workbook costs seconds, far too slow to do after every
    agent call, so durable per-result progress lands here instead and the
    workbook is flushed periodically. ``run_id`` and ``run_time`` identify the
    run as a whole -- they are stamped identically here and on the detail
    sheet, so a result can be matched across the two.
    """
    path = Path(csv_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path in _schema_checked:
        write_header = False
    else:
        write_header = _needs_header(path)
        _schema_checked.add(path)
    when = run_time.isoformat()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if write_header:
            writer.writerow(DETAIL_HEADERS)
        for outcome in outcomes:
            writer.writerow(_detail_row(outcome, run_id, when))
    return path


if os.name == "nt":
    import msvcrt

    def _try_lock(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def workbook_lock(workbook_path: Path | str):
    """Claim exclusive write ownership of a workbook for this process.

    Uses an OS-level lock on a sibling ``.lock`` file rather than the file's
    mere existence, so a killed run cannot leave a lock that blocks every
    future run -- the kernel drops the lock when the process dies. Acquisition
    is non-blocking by design: a second run fails immediately instead of
    queuing behind the first and appearing hung.
    """
    path = Path(workbook_path)
    lock_path = path.with_name(path.name + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        _try_lock(fd)
    except OSError:
        os.close(fd)
        raise RuntimeError(
            f"another run already holds the write lock for {path.name} "
            f"({lock_path}). Wait for it to finish, or stop it and retry."
        ) from None
    try:
        os.truncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, str(os.getpid()).encode("ascii"))
        yield
    finally:
        try:
            _unlock(fd)
        except OSError:
            pass
        os.close(fd)
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass  # another waiter may hold it open; the lock itself is released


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
    run_id: str,
    run_time: datetime,
    sheet: str | None = None,
    detail_sheet: str = DETAIL_SHEET_NAME,
    reset_detail: bool = False,
) -> Path:
    """Write ``outcomes`` into the workbook and save it in place.

    Only these outcomes are written. ``reset_detail`` recreates the detail
    sheet (use it on a run's first write); subsequent writes append, keeping
    checkpointing linear rather than rebuilding the whole sheet each time.
    Retries a locked file a bounded number of times, then raises so the caller
    can fall back to the progress CSV.
    """
    last: PermissionError | None = None
    for attempt in range(1, SAVE_ATTEMPTS + 1):
        try:
            return _write_once(
                workbook_path,
                outcomes,
                run_id=run_id,
                run_time=run_time,
                sheet=sheet,
                detail_sheet=detail_sheet,
                reset_detail=reset_detail,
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
    run_id: str,
    run_time: datetime,
    sheet: str | None = None,
    detail_sheet: str = DETAIL_SHEET_NAME,
    reset_detail: bool = False,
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
                # The reason lives on the detail sheet; the column keeps a small
                # vocabulary so it stays sortable and filterable.
                cell.value = ERROR_MARKER

        if reset_detail and detail_sheet in wb.sheetnames:
            del wb[detail_sheet]
        if detail_sheet in wb.sheetnames:
            detail = wb[detail_sheet]
        else:
            detail = wb.create_sheet(detail_sheet)
            detail.append(DETAIL_HEADERS)
            detail.freeze_panes = "A2"

        when = run_time.isoformat()
        for o in outcomes:
            detail.append(_detail_row(o, run_id, when))

        _save_atomically(wb, path)
        return path
    finally:
        wb.close()
