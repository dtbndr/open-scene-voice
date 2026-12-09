"""Is Hugging Face TTS usable here? Decided before any output file is written."""

from collections.abc import Mapping

from scenevoice.tools.hf_tts import find_hf_tts


def hf_tts_not_ready(environ: Mapping[str, str], model: str) -> str | None:
    """The plain sentence naming what is missing, or None when `scenevoice-hf-tts` and its model are present offline."""
    found = find_hf_tts(environ)
    return found if isinstance(found, str) else None
