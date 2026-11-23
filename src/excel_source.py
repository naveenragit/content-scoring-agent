"""Read the rows to score out of a workbook.

The sheet holds one text per row in a configurable text column (``text`` by
default), optionally an ``id`` column, and any other columns, which are left
alone. A cell holding an HTML fragment is flattened to plain text; anything
else is used as-is. This module handles reading only; writing results back is
``src.excel_writer``.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path

import openpyxl

DEFAULT_TEXT_COLUMN = "text"
ID_COLUMN = "id"

_LOOKS_LIKE_HTML = re.compile(r"</?[A-Za-z][^>]*>")
_DROP_ELEMENTS = re.compile(r"(?is)<(script|style|head)\b.*?</\1\s*>")
_BLOCK_BREAK = re.compile(r"(?i)<\s*(br|/p|/div|/tr|/li|/h[1-6])\b[^>]*>")
_TAG = re.compile(r"(?s)<[^>]+>")
_BLANK_LINES = re.compile(r"\n\s*\n+")


@dataclass
class TextRow:
    """One row to score, with its text already converted from HTML if needed."""

    sheet_row: int  # 1-based row number in the worksheet, for write-back
    record_id: str
    text: str


def html_to_text(raw: str) -> str:
    """Flatten an HTML fragment to readable text; leave plain text untouched."""
    if not raw:
        return ""
    # Plain text such as "costs < $5 and > $3" would be mangled by tag stripping.
    if not _LOOKS_LIKE_HTML.search(raw):
        return raw.strip()
    text = _DROP_ELEMENTS.sub(" ", raw)
    text = _BLOCK_BREAK.sub("\n", text)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ")
    text = "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())
    return _BLANK_LINES.sub("\n\n", text).strip()


def read_rows(
    workbook_path: Path | str,
    *,
    sheet: str | None = None,
    text_column: str = DEFAULT_TEXT_COLUMN,
    limit: int | None = None,
    skip: int = 0,
) -> tuple[list[str], list[TextRow]]:
    """Read the rows to score from the workbook.

    ``text_column`` is matched case-insensitively. ``skip`` drops that many
    data rows from the start; ``limit`` caps how many are returned. Returns the
    header list alongside the rows.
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
        text_key = text_column.strip().lower()
        if text_key not in index:
            raise ValueError(
                f"Sheet '{ws.title}' has no '{text_column}' column (pass "
                f"--text-column). Found: {[h for h in headers if h]}"
            )

        def cell(row: tuple, column: str) -> str:
            pos = index.get(column)
            if pos is None or pos >= len(row) or row[pos] is None:
                return ""
            return str(row[pos]).strip()

        out: list[TextRow] = []
        for offset, row in enumerate(rows):
            if offset < skip:
                continue
            if limit is not None and len(out) >= limit:
                break
            out.append(
                TextRow(
                    sheet_row=offset + 2,  # +1 for the header, +1 for 1-based rows
                    record_id=cell(row, ID_COLUMN),
                    text=html_to_text(cell(row, text_key)),
                )
            )
        return headers, out
    finally:
        wb.close()
