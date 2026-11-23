"""CLI: extract text from a PDF, score it with one Foundry agent, save to CSV.

Pipeline:
  1. Extract the full text of the input PDF (``src.pdf_extract``).
  2. Send the agent's instructions (system message) plus that text (a separate
     user message) to a Foundry model deployment, which returns an integer
     score in the agent's range -- or no score when the text holds no signal
     for the metric (``src.scorer``).
  3. Append a row -- run time, agent name, score -- to a CSV that acts as a
     stand-in table (``src.csv_store``).

Configuration (env vars, or a ``.env`` file in this folder):
    AI_FOUNDRY_PROJECT_ENDPOINT     (required) Foundry project endpoint.
    AZURE_AI_MODEL_DEPLOYMENT_NAME  (required) Model deployment name.
    AZURE_AI_API_VERSION            (optional) Defaults to 2024-10-21.
Run ``az login`` for Azure AD authentication.

Usage:
    python score_pdf.py <input.pdf> [--agent "agents/Customer Satisfaction.md"]
                        [--out scores.csv] [--max-chars N] [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Make `from src...` imports work when run as a script from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.agent_defs import DEFAULT_AGENT_DIR, load_agent  # noqa: E402
from src.csv_store import append_score, default_csv_path  # noqa: E402
from src.pdf_extract import extract_text  # noqa: E402

DEFAULT_AGENT_PATH = DEFAULT_AGENT_DIR / "Customer Satisfaction.md"


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Extract PDF text, score it with a Foundry agent, save to CSV.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("input_pdf", type=Path, help="Path to the PDF to score.")
    p.add_argument(
        "--agent",
        type=Path,
        default=DEFAULT_AGENT_PATH,
        help="Agent definition (.md) to score with; its file name is recorded as "
        f"the agent name. Default: {DEFAULT_AGENT_PATH}",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=None,
        help=f"CSV output path. Default: {default_csv_path()}",
    )
    p.add_argument(
        "--max-chars",
        type=int,
        default=None,
        help="Truncate document text to this many characters before scoring.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Extract text only; skip the model call and CSV write.",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])

    if not args.input_pdf.exists():
        print(f"error: input PDF not found: {args.input_pdf}", file=sys.stderr)
        return 2

    try:
        agent = load_agent(args.agent)
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report cleanly, no traceback
        print(f"error: could not load agent definition: {exc}", file=sys.stderr)
        return 2

    print(f"input:  {args.input_pdf}")
    print(f"agent:  {agent.name} ({agent.score_min}..{agent.score_max})")
    try:
        text = extract_text(args.input_pdf)
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report cleanly, no traceback
        print(f"error: could not extract PDF text: {exc}", file=sys.stderr)
        return 1
    print(f"extracted {len(text)} chars of text")

    if args.dry_run:
        preview = text[:500].replace("\f", "\n")
        print("--- dry run: first 500 chars ---")
        print(preview)
        return 0

    if not text.strip():
        print(
            "error: no extractable text found in the PDF (is it a scanned image?).",
            file=sys.stderr,
        )
        return 1

    # Imported lazily so --dry-run works without Azure deps configured.
    from src.scorer import score_document  # noqa: E402

    try:
        result = score_document(text, agent, max_chars=args.max_chars)
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report cleanly, no traceback
        print(f"error: scoring failed: {exc}", file=sys.stderr)
        return 1

    shown = "none (no relevant signal)" if result.score is None else result.score
    print(f"score:      {shown}")
    if result.rationale:
        print(f"rationale:  {result.rationale}")

    csv_path = append_score(
        agent_name=agent.name,
        score=result.score,
        source_file=args.input_pdf,
        rationale=result.rationale,
        evidence=result.evidence,
        confidence=result.confidence,
        csv_path=args.out,
    )
    print(f"wrote score to {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
