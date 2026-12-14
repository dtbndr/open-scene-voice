"""Thread-locked espeak-ng phonemizer seam."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from pathlib import Path

_PHONEMIZE_LOCK = threading.Lock()


def phonemize(sentences: Sequence[str], lang: str, *, espeak_data_dir: Path) -> list[str]:
    """Convert sentences to IPA strings using espeak-ng under a process-wide lock."""
    sentence_list = list(sentences)
    if not sentence_list:
        return []

    import espeakng_loader
    from phonemizer.backend import EspeakBackend
    from phonemizer.backend.espeak.wrapper import EspeakWrapper

    with _PHONEMIZE_LOCK:
        EspeakWrapper.set_library(espeakng_loader.get_library_path())
        EspeakWrapper.set_data_path(str(espeak_data_dir))
        backend = EspeakBackend(
            language=lang,
            preserve_punctuation=True,
            with_stress=True,
            language_switch="remove-flags",
        )
        result = backend.phonemize(sentence_list, strip=True)
    return [str(item) for item in result]
