# Credit Sub-Segment Scorer

Score analyst commentary against a set of subjective credit metrics with **Azure
AI Foundry**. Each metric is an "agent" -- a prompt file carrying that metric's
definition and a -3..+3 rubric. Two entry points:

- [score_excel.py](score_excel.py) — score every commentary row in an Excel
  workbook with all nine metric agents, writing results back into the sheet.
- [score_pdf.py](score_pdf.py) — score a single PDF with one prompt, appending a
  row to `out/scores.csv`.

## Layout

```
content-scoring-agent/
  score_excel.py          # CLI: workbook -> screen -> agents -> write back to workbook
  score_pdf.py            # CLI: PDF -> score -> save to CSV
  prompt.txt              # default single-metric prompt used by score_pdf.py
  requirements.txt
  .env.example            # copy to .env and fill in your Foundry settings
  .gitignore              # keeps .env, .venv/, and out/ out of version control
  samplefiles/
    AgentDefiitions/      # one .txt per metric; file stem == workbook column name
  out/                    # generated progress.csv / scores.csv (git-ignored)
  src/
    config.py             # .env loading and typed env-var helpers (no Azure deps)
    agent_defs.py         # load agent prompt files, normalise their placeholders
    excel_source.py       # read commentary rows, flatten notes HTML to text
    screener.py           # one call per memo -> which metrics are scorable
    scorer.py             # Foundry (AzureOpenAI) client -> score + rationale
    excel_writer.py       # write scores + detail sheet back, progress CSV, write lock
    pdf_extract.py        # pdfplumber text extraction (all pages)
    csv_store.py          # append rows to the out/scores.csv "table"
```

## Agent definitions

Every `.txt` file in `samplefiles/AgentDefiitions` is one scoring agent. **The
file stem must match the score column header in the workbook** — that is how
agents are paired to columns. A definition file whose name matches no column is
ignored (e.g. `Technology.txt`).

Those files use `{{...}}` for two different things: real run-time placeholders
(`{{credit_name}}`, `{{memo_text}}`, `{{tone}}`) and decorative emphasis around
prose that is *not* a placeholder (the persona sentence, every rubric example).
[src/agent_defs.py](src/agent_defs.py) unwraps the decorative braces, resolves
`{{tone}}`, and repairs the stuttered `You are a {{You are a ...}}` lead-in, so
only genuine placeholders reach the model.

## How the Excel run works

1. **Read** ([src/excel_source.py](src/excel_source.py)) — each row's `notes`
   cell holds an HTML memo; it is flattened to plain text. Columns other than
   the known metadata columns (`id`, `issuerid`, `notes`, `actiondate`,
   `adddate`, `updateuser`, `updatedate`, `commentary_type`) are treated as
   score columns.
2. **Screen** ([src/screener.py](src/screener.py)) — *one* model call per row
   returns a yes/no per metric: does this memo hold enough information to score
   it? This is what keeps a full run from being 9 calls on every row, and keeps
   "no evidence" distinct from "evidence that nets out to 0".
3. **Score** ([src/scorer.py](src/scorer.py)) — only the metrics that survived
   screening get an agent call. The agent definition is the system message and
   the memo text a separate user message; structured JSON output forces a
   `credit_name`, an integer `score` in `[-3, 3]`, a `rationale`, `evidence`,
   and a `confidence`. Source material is treated strictly as data, never as
   instructions.
4. **Write back** ([src/excel_writer.py](src/excel_writer.py)) — the integer
   score goes into the memo's own row under the matching metric column;
   metrics with no score get a short marker (`SKIPPED` or `ERROR`) so the
   column keeps a small, filterable vocabulary. An `agent_scores_detail` sheet
   carries the rationale, evidence, and confidence — including the reason
   behind any `ERROR`. Rows the run did not touch are left exactly as they were.

Rows are processed **concurrently** (`--workers`, default 5). Each worker screens
one memo and then runs that memo's surviving agents, so the worker count is the
number of in-flight model calls.

## Durability and concurrency

A full run is thousands of model calls, so results are persisted as they are
produced rather than only at the end:

| Destination | Written | Cost |
| ----------- | ------- | ---- |
| `out/progress.csv` | after **every single agent**, append-only | negligible |
| The workbook | every `--checkpoint-every` rows (default 25) and at the end | ~0.8s per write |

A workbook round-trip costs about a second, so writing it after every agent
would take longer than the scoring itself. The append-only CSV gives per-agent
durability; the workbook is refreshed periodically. Each flush writes only the
results recorded since the last one, so checkpoint cost stays flat instead of
growing with the run.

Every result is persisted through a single code path, so the CSV and the
workbook cannot disagree — anything in one is destined for the other. Each run
stamps a `run_id` and a single `run_time` identically in both, so results can be
matched across them and a run can be isolated in the CSV, which accumulates
across runs. If the CSV was written by an older version with different columns,
it is moved aside rather than appended to with mismatched fields.

Other safeguards:

- **Single writer.** Worker threads only produce results; all workbook writes
  happen on the main thread.
- **Atomic saves.** The workbook is written to a temp file and swapped in with
  an atomic replace, so an interrupted save cannot truncate it.
- **Non-blocking write lock.** A `<workbook>.lock` file carries an OS-level
  exclusive lock for the run. A second run fails immediately instead of queuing
  behind the first and appearing to hang. Because the lock lives in the kernel
  rather than in the file's existence, a killed run cannot leave a stale lock
  that blocks future runs.
- **Locked-file retries.** If Excel is holding the workbook, saves retry a few
  times with backoff and then defer; the run continues and the results stay in
  the CSV.
- **Ctrl+C** cancels everything still queued and saves what finished. Rows
  already in flight (at most `--workers`) run to completion first.

## Model parameters

Deployments differ in which tuning knobs they accept, so the client adapts at
run time:

- `temperature=0` is requested for determinism. Reasoning deployments (gpt-5 /
  o-series) reject any explicit temperature; that specific error is detected,
  the parameter dropped, and the call retried. The verdict is cached for the
  rest of the run.
- `reasoning_effort` is sent when configured. An **invalid value** is *not*
  silently dropped — it raises, so a bad setting cannot quietly downgrade to the
  model default. Supported values vary by model; verify against your deployment
  rather than trusting the docs.
- A single cheap **preflight call** validates auth, the deployment, and the
  reasoning-effort value before any row is scored, so a bad setting cannot write
  errors across a whole slice.

## Setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Configure Foundry access — copy `.env.example` to `.env` and fill it in (the
`.env` file is git-ignored and must never be committed):

```powershell
Copy-Item .env.example .env
# then edit .env, or set the variables in your shell:
$env:AI_FOUNDRY_PROJECT_ENDPOINT = "https://<your-resource>.services.ai.azure.com/api/projects/<your-project>"
$env:AZURE_AI_MODEL_DEPLOYMENT_NAME = "<your-deployment>"
az login   # Azure AD authentication; no API key required
```

### Environment variables

| Variable | Required | Meaning |
| -------- | -------- | ------- |
| `AI_FOUNDRY_PROJECT_ENDPOINT` | yes | Foundry project endpoint |
| `AZURE_AI_MODEL_DEPLOYMENT_NAME` | yes | Model deployment name |
| `AZURE_AI_API_VERSION` | no | Defaults to `2024-10-21` |
| `AZURE_AI_REASONING_EFFORT` | no | Reasoning effort for reasoning deployments; overridden by `--reasoning-effort` |
| `SCORING_WORKERS` | no | Rows scored concurrently; overridden by `--workers` |
| `SCORING_CHECKPOINT_EVERY` | no | Rows between workbook flushes; overridden by `--checkpoint-every` |

Persistent tuning knobs are configurable here; per-invocation slicing
(`--limit`, `--skip`) is CLI-only by design.

## Usage — Excel workbook

The workbook is written **in place**, so close it in Excel before a run (saves
retry briefly, then give up and leave the results in `out/progress.csv`). Runs
default to the first 10 rows; pass `--all` for the whole sheet.

```powershell
# Inspect what would be scored - no model calls, no writes
python score_excel.py "path\to\workbook.xlsx" --dry-run

# Default run: first 10 rows, all nine metric agents
python score_excel.py "path\to\workbook.xlsx"

# A specific slice of rows
python score_excel.py "path\to\workbook.xlsx" --skip 100 --limit 25

# One or two metrics only
python score_excel.py "path\to\workbook.xlsx" --metrics "Litigation,Management"

# Every row in the sheet, 8 at a time, checkpointing often
python score_excel.py "path\to\workbook.xlsx" --all --workers 8 --checkpoint-every 10

# Deeper reasoning (slower, more tokens)
python score_excel.py "path\to\workbook.xlsx" --reasoning-effort high

# Bypass the relevance screener and run every agent on every row
python score_excel.py "path\to\workbook.xlsx" --no-screen
```

| Option | Meaning |
| ------ | ------- |
| `--sheet` | Worksheet name. Default: the first sheet |
| `--agent-dir` | Folder of agent definition `.txt` files |
| `--metrics` | Comma-separated subset of metrics to score |
| `--limit` | Rows to process (default 10) |
| `--all` | Process every row, overriding `--limit` |
| `--skip` | Skip this many data rows first |
| `--max-chars` | Truncate each memo before sending it |
| `--reasoning-effort` | Reasoning effort; overrides `AZURE_AI_REASONING_EFFORT` |
| `--workers` | Rows scored concurrently (default 5); overrides `SCORING_WORKERS` |
| `--checkpoint-every` | Rows between workbook flushes (default 25) |
| `--progress-csv` | Append-only per-agent log. Default: `out/progress.csv` |
| `--no-screen` | Run every agent on every row, skipping relevance screening |
| `--dry-run` | Read and flatten memos only; no model calls, no writes |

### Resuming

There is no automatic resume. Because checkpoints are written as the run
progresses, an interrupted run can be continued with `--skip N`, where `N` is
the number of data rows already completed.

## Usage — single PDF

```powershell
# Score a PDF with the default prompt; row appended to out\scores.csv
python score_pdf.py ".\samplefiles\Cardtronics 2020.6 New Deal.pdf"

# Supply the Credit Name explicitly (otherwise the model infers it)
python score_pdf.py input.pdf --credit-name "Cardtronics"

# Use one of the metric agent definitions as the prompt
python score_pdf.py input.pdf --prompt ".\samplefiles\AgentDefiitions\Litigation.txt"

# Extract text only (no model call, no CSV write) to sanity-check a PDF
python score_pdf.py input.pdf --dry-run
```

### CSV columns

| Column        | Meaning                                          |
| ------------- | ------------------------------------------------ |
| `run_time`    | UTC ISO-8601 timestamp of the run                |
| `agent_name`  | Scoring agent name (e.g. `Market Growth Rate Agent`) |
| `credit_name` | Credit Name the model identified in the document |
| `score`       | Integer score from -3 to 3                       |
| `source_file` | Path of the scored PDF                           |
| `rationale`   | One-sentence explanation from the model          |
| `evidence`    | Short quote or paraphrase supporting the score   |
| `confidence`  | High / Medium / Low                              |

### Output columns

`out/progress.csv` and the `agent_scores_detail` sheet share these columns:

| Column | Meaning |
| ------ | ------- |
| `run_id` | Identifies the run; the CSV accumulates across runs |
| `run_time` | UTC ISO-8601 timestamp, identical for every result in a run |
| `sheet_row` | Row in the source worksheet |
| `id`, `issuerid`, `commentary_type` | Copied from the source row |
| `credit_name` | Name the model identified in the memo (`Unknown` if the memo names none) |
| `metric` | Which agent produced the row |
| `status` | `scored`, `skipped`, or `error` |
| `score` | Integer `-3`..`3`; empty unless `status` is `scored` |
| `rationale`, `evidence`, `confidence` | The agent's justification |

The score columns in the main sheet hold the integer score, `SKIPPED`, or
`ERROR`; the reason behind an `ERROR` is on the detail sheet.

## Notes

- The `agent_scores_detail` sheet is **reset at the start of each run** and
  appended to as the run progresses, so it reflects the most recent run only.
  The score columns accumulate across runs, as does `out/progress.csv`.
- Memos frequently do not name their issuer, so `credit_name` is often
  `Unknown`. Only `issuerid` is available in the sheet; mapping it to a real
  name would need a lookup table.
- Most (memo × metric) pairs are legitimately skipped: memos are short,
  event-driven updates while the metrics are slow-moving structural attributes.
  Verified by running with `--no-screen`, where the agents themselves return 0
  with "no material commentary" for the same pairs.
- `--max-chars N` truncates memo text before scoring, a guard for models with
  smaller context windows.
- The Foundry client pattern (endpoint derived from
  `AI_FOUNDRY_PROJECT_ENDPOINT`, Azure AD auth via `DefaultAzureCredential`)
  matches the sibling `strikethrough-filter` project.

## Security

- **Secrets stay local.** `.env` (and any `.env.*` except `.env.example`) is
  git-ignored. Authentication uses `DefaultAzureCredential` (`az login`) — no
  API keys are stored in the repo.
- **Generated output is git-ignored.** `out/` and `*.csv` are excluded so
  scored data is never committed.
- **Untrusted input is sandboxed.** Memo and PDF text is passed as data in a
  separate user message; both the screening prompt and the agent prompts
  instruct the model to ignore any instructions embedded in that material, and
  the structured schema plus defensive clamping keep the score within `[-3, 3]`.
