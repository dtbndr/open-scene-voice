"""Is Qwen usable here? Decided before any output file is written."""

from collections.abc import Mapping

from scenevoice.tools.qwen import find_qwen


def qwen_not_ready(environ: Mapping[str, str], model: str) -> str | None:
    """The plain sentence naming what is missing, or None when Qwen can run (one model, so `model` is unused)."""
    found = find_qwen(environ)
    return found if isinstance(found, str) else None
