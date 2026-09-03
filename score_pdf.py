"""CLI: extract text from a PDF, score it with a Foundry agent, save to CSV.

Pipeline:
  1. Extract the full text of the input PDF (``src.pdf_extract``).
  2. Send the scoring prompt (system message) plus that text (a separate user
     message) to a Foundry model deployment, which returns an integer score in
     [-3, 3] and the "Credit Name" -- supplied via --credit-name or inferred by
     the model (``src.scorer``).
  3. Append a row -- run time, agent name, Credit Name, score -- to a CSV that
     acts as a stand-in table (``src.csv_store``).

Configuration (env vars, or a ``.env`` file in this folder):
    AI_FOUNDRY_PROJECT_ENDPOINT     (required) Foundry project endpoint.
    AZURE_AI_MODEL_DEPLOYMENT_NAME  (required) Model deployment name.
    AZURE_AI_API_VERSION            (optional) Defaults to 2024-10-21.
Run ``az login`` for Azure AD authentication.

Usage:
    python score_pdf.py <input.pdf> [--agent-name NAME] [--credit-name NAME]
                        [--prompt prompt.txt] [--out scores.csv]
                        [--max-chars N] [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Make `from src...` imports work when run as a script from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.csv_store import append_score, default_csv_path  # noqa: E402
from src.pdf_extract import extract_text  # noqa: E402

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent / "prompt.txt"


def _load_prompt(prompt_arg: str | None) -> str:
    """Resolve the scoring prompt: inline string, file path, or the default file."""
    if prompt_arg:
        p = Path(prompt_arg)
        if p.exists():
            return p.read_text(encoding="utf-8").strip()
        return prompt_arg.strip()  # treat as an inline prompt string
    return DEFAULT_PROMPT_PATH.read_text(encoding="utf-8").strip()


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Extract PDF text, score it -3..3 with a Foundry agent, save to CSV.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("input_pdf", type=Path, help="Path to the PDF to score.")
    p.add_argument(
        "--agent-name",
        default="Market Growth Rate Agent",
        help="Name of the scoring agent, recorded in each CSV row. "
        "Default: 'Market Growth Rate Agent'.",
    )
    p.add_argument(
        "--credit-name",
        default=None,
        help="Credit Name to score, filled into the prompt's {{credit_name}} at "
        "run time. If omitted, the model infers it from the document.",
    )
    p.add_argument(
        "--prompt",
        default=None,
        help="Scoring prompt: a file path or an inline string. "
        "Default: prompt.txt next to this script.",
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

    print(f"input:  {args.input_pdf}")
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

    prompt = _load_prompt(args.prompt)

    # Imported lazily so --dry-run works without Azure deps configured.
    from src.scorer import score_document  # noqa: E402

    try:
        result = score_document(
            text, prompt, credit_name=args.credit_name, max_chars=args.max_chars
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report cleanly, no traceback
        print(f"error: scoring failed: {exc}", file=sys.stderr)
        return 1

    print(f"agent name:  {args.agent_name}")
    print(f"credit name: {result.credit_name}")
    print(f"score:       {result.score}")
    if result.rationale:
        print(f"rationale:   {result.rationale}")

    csv_path = append_score(
        agent_name=args.agent_name,
        credit_name=result.credit_name,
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
