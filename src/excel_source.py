"""Read analyst commentary rows out of the scoring workbook.

The sheet holds one memo per row: metadata in the leading columns, the memo
itself in ``notes`` as an HTML fragment, and one empty column per subjective
metric waiting to be scored. This module handles reading and HTML-to-text
conversion only; writing results back is ``src.excel_writer``.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path

import openpyxl

NOTES_COLUMN = "notes"

# Columns that carry row metadata; every other column is treated as a score column.
METADATA_COLUMNS = (
    "id",
    "issuerid",
    NOTES_COLUMN,
    "actiondate",
    "adddate",
    "updateuser",
    "updatedate",
    "commentary_type",
)

_DROP_ELEMENTS = re.compile(r"(?is)<(script|style|head)\b.*?</\1\s*>")
_BLOCK_BREAK = re.compile(r"(?i)<\s*(br|/p|/div|/tr|/li|/h[1-6])\b[^>]*>")
_TAG = re.compile(r"(?s)<[^>]+>")
_BLANK_LINES = re.compile(r"\n\s*\n+")


@dataclass
class MemoRow:
    """One commentary row, with its memo text already converted from HTML."""

    sheet_row: int  # 1-based row number in the worksheet, for write-back
    record_id: str
    issuer_id: str
    commentary_type: str
    text: str


def html_to_text(raw: str) -> str:
    """Flatten an HTML memo fragment to readable plain text."""
    if not raw:
        return ""
    text = _DROP_ELEMENTS.sub(" ", raw)
    text = _BLOCK_BREAK.sub("\n", text)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ")
    text = "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())
    return _BLANK_LINES.sub("\n\n", text).strip()


def read_headers(workbook_path: Path | str, sheet: str | None = None) -> list[str]:
    """Return the header row of the target sheet."""
    wb = openpyxl.load_workbook(workbook_path, data_only=True, read_only=True)
    try:
        ws = wb[sheet] if sheet else wb.worksheets[0]
        first = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), ())
        return [str(h).strip() if h is not None else "" for h in first]
    finally:
        wb.close()


def score_columns(headers: list[str]) -> list[str]:
    """Header names that are score columns (everything that isn't metadata)."""
    known = {c.lower() for c in METADATA_COLUMNS}
    return [h for h in headers if h and h.lower() not in known]


def read_memos(
    workbook_path: Path | str,
    *,
    sheet: str | None = None,
    limit: int | None = None,
    skip: int = 0,
) -> tuple[list[str], list[MemoRow]]:
    """Read commentary rows from the workbook.

    ``skip`` drops that many data rows from the start; ``limit`` caps how many
    are returned. Returns the header list alongside the rows so callers can
    locate the score columns.
    """
    path = Path(workbook_path)
    if not path.exists():
        raise FileNotFoundError(f"Workbook not found: {path}")

    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb[sheet] if sheet else wb.worksheets[0]
        rows = ws.iter_rows(min_row=1, values_only=True)
        header_values = next(rows, None)
        if header_values is None:
            raise ValueError(f"Sheet '{ws.title}' is empty.")
        headers = [str(h).strip() if h is not None else "" for h in header_values]
        index = {h.lower(): i for i, h in enumerate(headers) if h}
        if NOTES_COLUMN not in index:
            raise ValueError(
                f"Sheet '{ws.title}' has no '{NOTES_COLUMN}' column. Found: {headers}"
            )

        def cell(row: tuple, column: str) -> str:
            pos = index.get(column)
            if pos is None or pos >= len(row) or row[pos] is None:
                return ""
            return str(row[pos]).strip()

        memos: list[MemoRow] = []
        for offset, row in enumerate(rows):
            if offset < skip:
                continue
            if limit is not None and len(memos) >= limit:
                break
            memos.append(
                MemoRow(
                    sheet_row=offset + 2,  # +1 for the header, +1 for 1-based rows
                    record_id=cell(row, "id"),
                    issuer_id=cell(row, "issuerid"),
                    commentary_type=cell(row, "commentary_type"),
                    text=html_to_text(cell(row, NOTES_COLUMN)),
                )
            )
        return headers, memos
    finally:
        wb.close()
