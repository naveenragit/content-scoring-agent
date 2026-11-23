"""Load scoring agent definitions from a folder of Markdown files.

Each ``*.md`` file in ``agents/`` is one agent. The file stem is the metric
name -- and the workbook column its scores are written to. The file opens with
a small front-matter block, followed by the instructions sent to the model:

    ---
    description: One sentence on what the metric measures.
    score_min: 1
    score_max: 5
    ---
    <instructions: role, metric, task, constraints, rubric>

``templates/agent_instructions.template.md`` is the template to copy. Every
``[[TOKEN]]`` in it must be replaced; a file that still contains one is
rejected, so a half-finished copy can never reach the model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_AGENT_DIR = Path(__file__).resolve().parent.parent / "agents"

REQUIRED_KEYS = ("description", "score_min", "score_max")

# Unfilled template tokens, or run-time placeholders nothing will ever fill.
_UNFILLED = re.compile(r"\[\[.*?\]\]|\{\{.*?\}\}", re.DOTALL)


@dataclass(frozen=True)
class Agent:
    """One scoring agent: a metric, its score range, and its instructions."""

    name: str
    prompt: str
    description: str
    score_min: int
    score_max: int
    source_file: Path


def _parse_front_matter(text: str, path: Path) -> tuple[dict[str, str], str]:
    """Split ``text`` into its ``key: value`` front matter and the body."""
    lines = text.split("\n")
    if lines[0].strip() != "---":
        raise ValueError(f"{path.name}: must start with a '---' front-matter block")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError(f"{path.name}: front-matter block is never closed with '---'")

    meta: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError(f"{path.name}: front-matter line is not 'key: value': {line!r}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        meta[key.strip()] = value
    return meta, "\n".join(lines[end + 1 :]).strip()


def load_agent(path: Path | str) -> Agent:
    """Load and validate one agent definition file."""
    path = Path(path)
    # utf-8-sig drops a BOM; text-mode reads already turn CRLF into LF.
    text = path.read_text(encoding="utf-8-sig")

    leftover = _UNFILLED.findall(text)
    if leftover:
        example = " ".join(leftover[0].split())[:60]
        raise ValueError(
            f"{path.name}: {len(leftover)} unfilled template token(s) remain, "
            f"e.g. {example}"
        )

    meta, body = _parse_front_matter(text, path)
    missing = [k for k in REQUIRED_KEYS if not meta.get(k)]
    if missing:
        raise ValueError(f"{path.name}: front matter is missing {', '.join(missing)}")
    try:
        low, high = int(meta["score_min"]), int(meta["score_max"])
    except ValueError:
        raise ValueError(f"{path.name}: score_min and score_max must be integers") from None
    if low >= high:
        raise ValueError(f"{path.name}: score_min ({low}) must be below score_max ({high})")
    if not body:
        raise ValueError(f"{path.name}: no instructions after the front matter")

    return Agent(
        name=path.stem.strip(),
        prompt=body,
        description=meta["description"],
        score_min=low,
        score_max=high,
        source_file=path,
    )


def load_agents(
    agent_dir: Path | str | None = None,
    *,
    only: list[str] | None = None,
) -> dict[str, Agent]:
    """Load agent definitions keyed by metric name (file stem).

    ``only`` restricts the result to the named metrics, in that order. Only the
    selected files are parsed, so a broken file elsewhere in the folder cannot
    block unrelated metrics.
    """
    directory = Path(agent_dir) if agent_dir is not None else DEFAULT_AGENT_DIR
    if not directory.is_dir():
        raise FileNotFoundError(f"Agent definitions folder not found: {directory}")

    paths = {p.stem.strip(): p for p in sorted(directory.glob("*.md"))}
    if not paths:
        raise FileNotFoundError(f"No agent definitions (*.md) found in {directory}")

    names = list(paths) if only is None else only
    missing = [m for m in names if m not in paths]
    if missing:
        raise KeyError(
            f"No agent definition for: {', '.join(missing)}. "
            f"Available: {', '.join(paths)}"
        )
    return {m: load_agent(paths[m]) for m in names}
