"""PDF text extraction.

Thin wrapper around ``pdfplumber`` that concatenates the text of every page
into a single string, mirroring the extraction approach used elsewhere in this
repository (``pdfplumber.open(path)`` -> ``page.extract_text()``).
"""

from __future__ import annotations

from pathlib import Path

import pdfplumber


def extract_text(pdf_path: Path | str) -> str:
    """Return the full plain text of ``pdf_path`` (all pages concatenated).

    Pages are separated by a form-feed so downstream consumers can still tell
    page boundaries apart if they care; most callers can ignore it.
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    pages: list[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text() or "")
    return "\f".join(pages).strip()
