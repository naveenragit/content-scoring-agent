"""CLI: score analyst commentary rows in an Excel workbook with Foundry agents.

Pipeline, one memo row at a time:
  1. Read the row's ``notes`` HTML and flatten it to text (``src.excel_source``).
  2. Screen it once against every metric to decide which ones the memo actually
     has enough information to score (``src.screener``).
  3. Run only the agents that survived screening. Each agent definition is a
     ``.txt`` prompt in ``samplefiles/AgentDefiitions``, named after the score
     column it fills (``src.agent_defs`` -> ``src.scorer``).
  4. Write the integer scores back into the workbook's metric columns --
     ``SKIPPED`` where screening said no -- plus a detail sheet holding each
     agent's rationale, evidence, and confidence (``src.excel_writer``).

Configuration (env vars, or a ``.env`` file in this folder):
    AI_FOUNDRY_PROJECT_ENDPOINT     (required) Foundry project endpoint.
    AZURE_AI_MODEL_DEPLOYMENT_NAME  (required) Model deployment name.
    AZURE_AI_API_VERSION            (optional) Defaults to 2024-10-21.
Run ``az login`` for Azure AD authentication.

Usage:
    python score_excel.py <workbook.xlsx> [--limit N | --all] [--skip N]
                          [--metrics "Litigation,Management"] [--dry-run]
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# Make `from src...` imports work when run as a script from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.agent_defs import DEFAULT_AGENT_DIR, load_agents  # noqa: E402
from src.excel_source import MemoRow, read_memos, score_columns  # noqa: E402
from src.excel_writer import (  # noqa: E402
    MetricOutcome,
    append_progress,
    workbook_lock,
    write_results,
)
from src.scorer import load_env  # noqa: E402 - stdlib-only at import time

DEFAULT_LIMIT = 10  # keep development runs cheap; --all processes the sheet
DEFAULT_WORKERS = 5
DEFAULT_CHECKPOINT = 25  # rows between workbook flushes
DEFAULT_PROGRESS_CSV = Path(__file__).resolve().parent / "out" / "progress.csv"

_progress_lock = threading.Lock()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        print(f"warning: {name}={raw!r} is not an integer; using {default}", file=sys.stderr)
        return default


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Score workbook commentary rows -3..3 with Foundry agents.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("workbook", type=Path, help="Path to the .xlsx workbook to score.")
    p.add_argument(
        "--sheet",
        default=None,
        help="Worksheet name. Default: the first sheet.",
    )
    p.add_argument(
        "--agent-dir",
        type=Path,
        default=DEFAULT_AGENT_DIR,
        help=f"Folder of agent definition .txt files. Default: {DEFAULT_AGENT_DIR}",
    )
    p.add_argument(
        "--metrics",
        default=None,
        help="Comma-separated subset of metrics to score. Default: every score "
        "column in the sheet that has a matching agent definition.",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"Number of memo rows to process. Default: {DEFAULT_LIMIT}.",
    )
    p.add_argument(
        "--all",
        action="store_true",
        help="Process every row in the sheet (overrides --limit).",
    )
    p.add_argument(
        "--skip",
        type=int,
        default=0,
        help="Skip this many data rows before processing.",
    )
    p.add_argument(
        "--max-chars",
        type=int,
        default=None,
        help="Truncate each memo to this many characters before sending it.",
    )
    p.add_argument(
        "--reasoning-effort",
        default=None,
        help="Reasoning effort for reasoning deployments (none, minimal, low, "
        "medium, high, xhigh, max -- support varies by model). Overrides "
        "AZURE_AI_REASONING_EFFORT. Ignored by models without the parameter.",
    )
    p.add_argument(
        "--workers",
        type=int,
        default=_env_int("SCORING_WORKERS", DEFAULT_WORKERS),
        help="Rows scored concurrently. Overrides SCORING_WORKERS. "
        f"Default: {DEFAULT_WORKERS}. Use 1 for sequential.",
    )
    p.add_argument(
        "--checkpoint-every",
        type=int,
        default=DEFAULT_CHECKPOINT,
        help=f"Flush results to the workbook every N completed rows. Default: "
        f"{DEFAULT_CHECKPOINT}. Every result is appended to the progress CSV "
        "immediately regardless.",
    )
    p.add_argument(
        "--progress-csv",
        type=Path,
        default=None,
        help=f"Append-only CSV written as each agent finishes. Default: "
        f"{DEFAULT_PROGRESS_CSV}",
    )
    p.add_argument(
        "--no-screen",
        action="store_true",
        help="Skip relevance screening and run every agent on every row.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Read and flatten the memos only; no model calls, no workbook write.",
    )
    return p.parse_args(argv)


def _resolve_metrics(
    headers: list[str], agent_dir: Path, requested: str | None
) -> tuple[dict, list[str]]:
    """Pair the sheet's score columns with their agent definitions."""
    available = load_agents(agent_dir)
    columns = score_columns(headers)

    if requested:
        wanted = [m.strip() for m in requested.split(",") if m.strip()]
        missing_cols = [m for m in wanted if m not in columns]
        if missing_cols:
            raise KeyError(
                f"No column in the sheet for metric(s): {', '.join(missing_cols)}. "
                f"Score columns are: {', '.join(columns)}"
            )
    else:
        wanted = [c for c in columns if c in available]

    if not wanted:
        raise KeyError(
            "No score column matches an agent definition. "
            f"Columns: {', '.join(columns)}. Agents: {', '.join(sorted(available))}"
        )

    agents = load_agents(agent_dir, only=wanted)
    unused = [c for c in columns if c not in agents]
    return agents, unused


def _process_row(
    memo: MemoRow,
    agents: dict,
    summaries: dict[str, str],
    *,
    no_screen: bool,
    max_chars: int | None,
    on_outcome,
) -> tuple[list[MetricOutcome], list[str]]:
    """Screen one memo, score the metrics that survive, and report both.

    Runs on a worker thread, so it returns its log lines instead of printing
    them; ``on_outcome`` is called as each agent finishes.
    """
    from src.scorer import score_document
    from src.screener import screen_metrics

    log: list[str] = []
    outcomes: list[MetricOutcome] = []
    screen_error: str | None = None

    if not memo.text.strip():
        log.append("  empty memo - skipping all metrics")
        relevance = dict.fromkeys(agents, False)
    elif no_screen:
        relevance = dict.fromkeys(agents, True)
    else:
        try:
            relevance = screen_metrics(memo.text, summaries, max_chars=max_chars)
        except Exception as exc:  # noqa: BLE001 - keep going on the next row
            # A failed screen is an error, not a finding of "no information".
            screen_error = f"screening failed: {exc}"
            log.append(f"  {screen_error}")
            relevance = dict.fromkeys(agents, False)
        else:
            chosen = [m for m, ok in relevance.items() if ok]
            log.append(f"  scorable: {', '.join(chosen) if chosen else '(none)'}")

    for metric, agent in agents.items():
        base = dict(
            sheet_row=memo.sheet_row,
            record_id=memo.record_id,
            issuer_id=memo.issuer_id,
            commentary_type=memo.commentary_type,
            metric=metric,
        )
        if screen_error is not None:
            outcome = MetricOutcome(**base, status="error", rationale=screen_error)
        elif not relevance.get(metric):
            outcome = MetricOutcome(
                **base,
                status="skipped",
                rationale="Memo lacks sufficient information for this metric.",
            )
        else:
            try:
                result = score_document(memo.text, agent.prompt, max_chars=max_chars)
            except Exception as exc:  # noqa: BLE001 - keep going on the next metric
                log.append(f"    {metric}: error - {exc}")
                outcome = MetricOutcome(**base, status="error", rationale=str(exc))
            else:
                log.append(
                    f"    {metric}: {result.score:+d} ({result.confidence}) {result.rationale}"
                )
                outcome = MetricOutcome(
                    **base,
                    status="scored",
                    credit_name=result.credit_name,
                    score=result.score,
                    rationale=result.rationale,
                    evidence=result.evidence,
                    confidence=result.confidence,
                )
        outcomes.append(outcome)
        on_outcome(outcome)

    return outcomes, log


def main(argv: list[str] | None = None) -> int:
    load_env()  # a .env may supply CLI defaults, so load it before parsing
    args = _parse_args(argv if argv is not None else sys.argv[1:])

    if not args.workbook.exists():
        print(f"error: workbook not found: {args.workbook}", file=sys.stderr)
        return 2

    try:
        with workbook_lock(args.workbook):
            return _run(args)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace) -> int:
    limit = None if args.all else args.limit
    try:
        headers, memos = read_memos(
            args.workbook, sheet=args.sheet, limit=limit, skip=args.skip
        )
    except PermissionError:
        print(
            f"error: {args.workbook.name} is open in another program (close Excel "
            "and retry).",
            file=sys.stderr,
        )
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report cleanly, no traceback
        print(f"error: could not read the workbook: {exc}", file=sys.stderr)
        return 1

    try:
        agents, unused = _resolve_metrics(headers, args.agent_dir, args.metrics)
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report cleanly, no traceback
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"workbook: {args.workbook}")
    print(f"rows:     {len(memos)}" + ("" if args.all else f" (limit {args.limit})"))
    print(f"agents:   {', '.join(agents)}")
    if unused:
        print(f"ignored columns (no agent definition): {', '.join(unused)}")

    if args.dry_run:
        for memo in memos:
            preview = memo.text[:200].replace("\n", " ")
            print(
                f"  row {memo.sheet_row} | id {memo.record_id} | issuer "
                f"{memo.issuer_id} | {memo.commentary_type} | {len(memo.text)} chars"
                f"\n      {preview}"
            )
        return 0

    # Imported lazily so --dry-run works without Azure deps configured.
    from src.scorer import (  # noqa: E402
        chat_completion,
        get_client,
        get_deployment,
        get_reasoning_effort,
        set_reasoning_effort,
    )

    set_reasoning_effort(args.reasoning_effort)

    # One cheap call up front validates auth, the deployment, and the reasoning
    # effort. Without it a bad setting fails on every row and that verdict gets
    # written back over the whole slice.
    try:
        get_client()
        chat_completion(
            model=get_deployment(),
            messages=[{"role": "user", "content": "Reply with the single word: ok"}],
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report cleanly, no traceback
        print(f"error: Foundry preflight failed: {exc}", file=sys.stderr)
        return 1

    effort = get_reasoning_effort()
    if effort:
        print(f"reasoning effort: {effort}")

    workers = max(1, args.workers)
    progress_csv = args.progress_csv or DEFAULT_PROGRESS_CSV
    print(f"workers:  {workers}")
    print(f"progress: {progress_csv}")

    summaries = {name: agent.summary for name, agent in agents.items()}
    results: dict[int, list[MetricOutcome]] = {}

    def record(outcome: MetricOutcome) -> None:
        with _progress_lock:
            append_progress(progress_csv, [outcome])

    def ordered() -> list[MetricOutcome]:
        return [o for row in sorted(results) for o in results[row]]

    def flush() -> None:
        write_results(args.workbook, ordered(), sheet=args.sheet)

    interrupted = False
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                _process_row,
                memo,
                agents,
                summaries,
                no_screen=args.no_screen,
                max_chars=args.max_chars,
                on_outcome=record,
            ): memo
            for memo in memos
        }
        try:
            for future in as_completed(futures):
                memo = futures[future]
                try:
                    row_outcomes, log = future.result()
                except Exception as exc:  # noqa: BLE001 - one bad row must not kill the run
                    log = [f"  row failed: {exc}"]
                    row_outcomes = [
                        MetricOutcome(
                            sheet_row=memo.sheet_row,
                            record_id=memo.record_id,
                            issuer_id=memo.issuer_id,
                            commentary_type=memo.commentary_type,
                            metric=metric,
                            status="error",
                            rationale=str(exc),
                        )
                        for metric in agents
                    ]
                    for outcome in row_outcomes:
                        record(outcome)
                results[memo.sheet_row] = row_outcomes
                done += 1
                print(f"\n[{done}/{len(memos)}] row {memo.sheet_row} (id {memo.record_id})")
                for line in log:
                    print(line)
                if args.checkpoint_every > 0 and done % args.checkpoint_every == 0:
                    try:
                        flush()
                        print(f"  -- checkpoint: {done} rows written to the workbook")
                    except PermissionError:
                        print(
                            "  -- checkpoint skipped: workbook is open elsewhere "
                            f"(results still going to {progress_csv})",
                            file=sys.stderr,
                        )
                    except Exception as exc:  # noqa: BLE001 - progress CSV still holds it
                        print(f"  -- checkpoint failed: {exc}", file=sys.stderr)
        except KeyboardInterrupt:
            interrupted = True
            print("\ninterrupted - saving completed rows...", file=sys.stderr)
            for future in futures:
                future.cancel()

    counts = Counter(o.status for o in ordered())

    try:
        flush()
    except PermissionError:
        print(
            f"\nerror: cannot write {args.workbook.name} - it is open in another "
            f"program. Results are safe in {progress_csv}.",
            file=sys.stderr,
        )
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report cleanly, no traceback
        print(
            f"\nerror: could not write results: {exc}. Results are safe in "
            f"{progress_csv}.",
            file=sys.stderr,
        )
        return 1

    print(
        f"\nscored {counts['scored']}, skipped {counts['skipped']}, "
        f"errored {counts['error']} across {len(results)} rows"
    )
    print(f"wrote results to {args.workbook}")
    print(f"per-agent log: {progress_csv}")
    return 1 if interrupted else 0


if __name__ == "__main__":
    raise SystemExit(main())
