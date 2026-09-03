"""Environment configuration shared by the CLIs.

Deliberately free of Azure/OpenAI imports so that ``--dry-run`` and CLI default
resolution keep working when the SDKs are absent or unconfigured. ``scorer.py``
imports ``load_env`` from here rather than owning it, so nothing depends on
that module staying import-light.

Persistent tuning knobs (worker count, reasoning effort, checkpoint interval)
are read from the environment. Per-invocation slicing (``--limit``, ``--skip``)
is CLI-only by design.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def load_env() -> None:
    """Load the nearest ``.env`` so settings are available as env vars."""
    try:
        from dotenv import load_dotenv
    except Exception:
        return
    here = Path(__file__).resolve()
    for parent in [here.parent, *here.parents]:
        candidate = parent / ".env"
        if candidate.exists():
            load_dotenv(candidate, override=False)
            return


def env_str(name: str) -> str | None:
    """Return a non-empty environment value, or ``None``."""
    load_env()
    return os.environ.get(name, "").strip() or None


def env_int(name: str, default: int) -> int:
    """Return an integer environment value, falling back on anything unusable."""
    raw = env_str(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        print(
            f"warning: {name}={raw!r} is not an integer; using {default}",
            file=sys.stderr,
        )
        return default
