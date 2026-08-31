"""Load scoring agent definitions from a folder of ``.txt`` prompt files.

Each file in ``samplefiles/AgentDefiitions`` is one agent: the file stem is the
metric name (and matches a score column header in the workbook), and the file
body is the scoring prompt -- persona, metric definition, task, -3..+3 rubric,
and output format.

Those files use ``{{...}}`` braces for two different things:

  * real run-time placeholders -- ``{{credit_name}}``, ``{{memo_text}}``,
    ``{{tone}}``
  * decorative emphasis around prose that is *not* a placeholder -- the persona
    sentence and every rubric example

``load_agents`` unwraps the decorative braces so only the real placeholders
survive for ``src.scorer`` to fill.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_AGENT_DIR = Path(__file__).resolve().parent.parent / "samplefiles" / "AgentDefiitions"

# Placeholders the scorer fills at run time; everything else in {{ }} is prose.
_REAL_PLACEHOLDERS = {"credit_name", "memo_text", "tone"}

_BRACED = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_TONE_LABEL = re.compile(r"\{\{tone\}\}\s*:\s*")
_METRIC_LINE = re.compile(r"^\s*Metric:\s*(.+)$", re.MULTILINE)
# The persona placeholder is written as "You are a {{You are a ...}}", so
# unwrapping it leaves the lead-in stuttered.
_STUTTERED_PERSONA = re.compile(r"\bYou are an?\s+(?=You are an?\b)", re.IGNORECASE)

_DEFAULT_TONE = "objective, analytical, and evidence-based"


@dataclass(frozen=True)
class Agent:
    """One scoring agent: a metric name and the prompt that scores it."""

    name: str
    prompt: str
    summary: str
    source_file: Path


def _unwrap_decorative_braces(text: str) -> str:
    """Drop ``{{ }}`` around prose, keep the real run-time placeholders."""

    def repl(match: re.Match[str]) -> str:
        inner = match.group(1)
        return match.group(0) if inner.strip() in _REAL_PLACEHOLDERS else inner.strip()

    return _STUTTERED_PERSONA.sub("", _BRACED.sub(repl, text))


def _resolve_tone(text: str, tone: str) -> str:
    # "Tone ... should be {{tone}}: objective, analytical..." already names the
    # tone after the colon, so drop the placeholder rather than duplicating it.
    text = _TONE_LABEL.sub("", text)
    return text.replace("{{tone}}", tone)


def _extract_summary(text: str, name: str) -> str:
    """One-line description of the metric, used by the relevance screener."""
    match = _METRIC_LINE.search(text)
    if not match:
        return name
    line = re.sub(r"\s+", " ", match.group(1)).strip()
    # Rubric details follow the em dash; the lead-in sentence is enough.
    head = re.split(r"\s+Relevant dimensions include:", line, maxsplit=1)[0]
    return head[:400].strip()


def load_agents(
    agent_dir: Path | str | None = None,
    *,
    only: list[str] | None = None,
    tone: str = _DEFAULT_TONE,
) -> dict[str, Agent]:
    """Load every ``*.txt`` agent definition, keyed by metric name (file stem).

    ``only`` restricts the result to the named metrics, in that order.
    """
    directory = Path(agent_dir) if agent_dir is not None else DEFAULT_AGENT_DIR
    if not directory.is_dir():
        raise FileNotFoundError(f"Agent definitions folder not found: {directory}")

    agents: dict[str, Agent] = {}
    for path in sorted(directory.glob("*.txt")):
        raw = path.read_text(encoding="utf-8-sig").strip()
        if not raw:
            continue
        prompt = _resolve_tone(_unwrap_decorative_braces(raw), tone)
        name = path.stem.strip()
        agents[name] = Agent(
            name=name,
            prompt=prompt,
            summary=_extract_summary(raw, name),
            source_file=path,
        )

    if not agents:
        raise FileNotFoundError(f"No agent definitions (*.txt) found in {directory}")

    if only is None:
        return agents

    missing = [m for m in only if m not in agents]
    if missing:
        raise KeyError(
            f"No agent definition for: {', '.join(missing)}. "
            f"Available: {', '.join(sorted(agents))}"
        )
    return {m: agents[m] for m in only}
