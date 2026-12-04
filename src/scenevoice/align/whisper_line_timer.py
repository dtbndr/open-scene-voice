"""The local line timer: `whisper-cli` words matched to the script, one scene at a time.

Every local failure is a plain `Failure(kind "other")` in local wording, never a provider error.
"""

import hashlib
import json
from collections.abc import Callable, Mapping
from pathlib import Path

from scenevoice.align.match_scene import match_scene
from scenevoice.align.parse_transcription import parse_transcription
from scenevoice.align.scene_timings import SceneTimings
from scenevoice.align.split_sentences import split_sentences
from scenevoice.align.word_tokens import word_tokens
from scenevoice.pack import LineTiming
from scenevoice.progress import Failure
from scenevoice.synth import PlanScene, SceneWav
from scenevoice.tools.run import run_folder
from scenevoice.tools.whisper import Whisper, find_whisper, read_segments, transcribe

LocalAligner = Callable[[PlanScene, SceneWav], SceneTimings | Failure]
LocalAlignerFactory = Callable[[Mapping[str, str], str | Path], LocalAligner]

# 5000 characters (304 s of audio) took 6.7 s on base.en with Apple Metal (2026-12-03); the margin is for
# larger models and machines without it.
_BASE_TIMEOUT = 600.0
_TIMEOUT_PER_AUDIO_SECOND = 2.0
_SAMPLE_RATE = 24000

# Non-speech marks such as `[BLANK_AUDIO]` or `(soft music)`, which arrive split across word entries.
_CLOSERS = {"[": "]", "(": ")", "*": "*"}
_MARK_WORDS_LIMIT = 8

_NO_WORDS = "whisper-cli heard no words in this audio"
_UNREADABLE = "whisper-cli wrote output SceneVoice cannot read"
_NO_FILES = "could not write the temporary files for line timing in the project folder"


class AlignerUnavailable(Exception):
    """The message is the sentence shown to the user; no traceback detail rides along."""


def make_whisper_aligner(environ: Mapping[str, str], directory: str | Path) -> LocalAligner:
    """Check presence once; run files go in `directory`. Raises AlignerUnavailable naming what is missing."""
    whisper = find_whisper(environ)
    if not isinstance(whisper, Whisper):
        raise AlignerUnavailable(whisper)

    def align(scene: PlanScene, wav: SceneWav) -> SceneTimings | Failure:
        sentences = split_sentences(scene.body)
        matches: list[tuple[int | None, bool]] = [(None, False)] * len(sentences)
        if any(word_tokens(sentence) for sentence in sentences):
            heard = _hear(whisper, wav, Path(directory), environ)
            if isinstance(heard, Failure):
                return heard
            matches = match_scene(sentences, heard)
        lines = [LineTiming(text, *match) for text, match in zip(sentences, matches, strict=True)]
        return SceneTimings(scene.ordinal, hashlib.sha256(wav.data).hexdigest(), lines)

    return align


def _hear(
    whisper: Whisper, wav: SceneWav, directory: Path, environ: Mapping[str, str]
) -> list[tuple[str, float]] | Failure:
    """(token, start seconds) pairs for one scene, or why there are none."""
    timeout = _BASE_TIMEOUT + _TIMEOUT_PER_AUDIO_SECOND * wav.frames / _SAMPLE_RATE
    try:
        with run_folder(directory) as folder:
            raw = transcribe(whisper, wav.data, folder, environ=environ, timeout=timeout)
    except OSError:
        return Failure(_NO_FILES, kind="other")
    if isinstance(raw, str):
        return Failure(raw, kind="other")
    segments = read_segments(raw)
    if segments is None:
        return Failure(_UNREADABLE, kind="other")
    words = _spoken_words(segments)
    if not any(word_tokens(word) for word, _ in words):
        return Failure(_NO_WORDS, kind="other")
    body = {"words": [{"word": word, "start": start_ms / 1000} for word, start_ms in words]}
    heard = parse_transcription(json.dumps(body).encode("utf-8"))
    return Failure(_UNREADABLE, kind="other") if isinstance(heard, str) else heard


def _spoken_words(segments: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """Whisper's entries as (word, start ms): empty ones dropped, a piece without a leading space joined to the
    word before it, a start that steps back raised to the previous one, and non-speech marks removed."""
    words: list[tuple[str, int]] = []
    previous = 0
    for text, start_ms in segments:
        piece = text.strip()
        if not piece:
            continue
        if words and not text.startswith(" "):
            words[-1] = (words[-1][0] + piece, words[-1][1])
            continue
        previous = max(previous, start_ms)
        words.append((piece, previous))
    kept: list[tuple[str, int]] = []
    index = 0
    while index < len(words):
        end = _mark_end(words, index)
        if end is None:
            kept.append(words[index])
            index += 1
        else:
            index = end + 1
    return kept


def _mark_end(words: list[tuple[str, int]], start: int) -> int | None:
    """The index of the entry closing a non-speech mark opened at `start`; None when it opens none."""
    first = words[start][0]
    closer = _CLOSERS.get(first[0])
    if closer is None:
        return None
    for index in range(start, min(start + _MARK_WORDS_LIMIT, len(words))):
        tail = words[index][0].rstrip(".,!?;:")
        if tail.endswith(closer) and (index > start or len(tail) > 1):
            return index
    return None
