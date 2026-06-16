# Credit Sub-Segment Scorer

Extract the full text from a PDF, send it to an **Azure AI Foundry** model
deployment with a scoring prompt, and get back an integer **score from -3 to 3**
plus the document's **Credit Name**. Each run appends a row to a CSV
(`out/scores.csv`) that stands in for a real table.

## Layout

```
credit-sub-segment-scorer/
  score_pdf.py            # CLI: extract -> score -> save to CSV
  prompt.txt              # default scoring prompt (edit to fit your use case)
  requirements.txt
  .env.example            # copy to .env and fill in your Foundry settings
  .gitignore              # keeps .env, .venv/, and out/ out of version control
  samplefiles/            # example input PDF(s)
  out/                    # generated scores.csv (git-ignored)
  src/
    pdf_extract.py        # pdfplumber text extraction (all pages)
    scorer.py             # Foundry (AzureOpenAI) client -> {credit_name, score}
    csv_store.py          # append rows to the out/scores.csv "table"
```

## How it works

1. **Extract** ([src/pdf_extract.py](src/pdf_extract.py)) — `pdfplumber` reads
   every page and concatenates the text.
2. **Score** ([src/scorer.py](src/scorer.py)) — the scoring prompt is sent as
   the system message and the extracted text as a separate user message, in a
   single inference request. The prompt's `{{credit_name}}` placeholder is
   filled from `--credit-name` at run time (or left for the model to infer).
   Structured JSON output forces a result containing `credit_name`, an integer
   `score` in `[-3, 3]`, and a one-sentence `rationale`. The source material is
   treated strictly as data, never as instructions.
3. **Save** ([src/csv_store.py](src/csv_store.py)) — a row with the run time,
   agent name, Credit Name, score, source file, and rationale is appended to
   `out/scores.csv` (a header is written when the file is first created).

## Setup

```powershell
# From inside credit-sub-segment-scorer/
python -m venv .venv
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

## Usage

```powershell
# Score a PDF with the default prompt; row appended to out\scores.csv
python score_pdf.py ".\samplefiles\Cardtronics 2020.6 New Deal.pdf"

# Supply the Credit Name explicitly (otherwise the model infers it)
python score_pdf.py input.pdf --credit-name "Cardtronics"

# Custom prompt file and CSV destination
python score_pdf.py input.pdf --prompt prompt.txt --out out\scores.csv

# Inline prompt string instead of a file
python score_pdf.py input.pdf --prompt "Score liquidity risk -3..3"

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

## Notes

- The default output is `out/scores.csv` in the project folder, so repeated
  runs accumulate rows. Pass `--out` to control it.
- `--agent-name` labels each row with the scoring agent (default
  `Market Growth Rate Agent`).
- `--max-chars N` truncates the document text before scoring, a guard for
  models with smaller context windows.
- The Foundry client pattern (endpoint derived from
  `AI_FOUNDRY_PROJECT_ENDPOINT`, Azure AD auth via `DefaultAzureCredential`)
  matches the sibling `strikethrough-filter` project.

## Security

- **Secrets stay local.** `.env` (and any `.env.*` except `.env.example`) is
  git-ignored. Authentication uses `DefaultAzureCredential` (`az login`) — no
  API keys are stored in the repo.
- **Generated output is git-ignored.** `out/` and `*.csv` are excluded so
  scored data is never committed.
- **Untrusted input is sandboxed.** Extracted PDF text is passed as data in a
  separate user message; the system prompt instructs the model to ignore any
  instructions embedded in that material, and the structured schema plus
  defensive clamping keep the score within `[-3, 3]`.
