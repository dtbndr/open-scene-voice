"""Local line-timing aligners: on-demand `scenevoice-local` ASR and loopback Local HTTP ASR."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from pathlib import Path

from scenevoice.align.match_scene import match_scene
from scenevoice.align.parse_transcription import parse_transcription
from scenevoice.align.scene_timings import SceneTimings
from scenevoice.align.split_sentences import split_sentences
from scenevoice.markup import strip_markup
from scenevoice.pack import LineTiming
from scenevoice.progress import Failure
from scenevoice.synth import PlanScene, SceneWav
from scenevoice.tools.local_http import (
    LocalHttpError,
    find_local_http_asr,
    transcribe_local_http,
)
from scenevoice.tools.local_starter import (
    LOCAL_STARTER_TOOL,
    LocalStarterError,
    LocalStarterServer,
    probe_local_starter,
)

LocalAligner = Callable[[PlanScene, SceneWav], SceneTimings | Failure]
LocalAlignerFactory = Callable[[Mapping[str, str], str | Path], LocalAligner]

_ASR_MODEL_HINT = " (set SCENEVOICE_LOCAL_HTTP_ASR_MODEL if your server requires a specific model name)"


class AlignerUnavailable(Exception):
    """The message is the sentence shown to the user; no traceback detail rides along."""


def _align_transcription(scene: PlanScene, wav: SceneWav, raw_body: bytes) -> SceneTimings | Failure:
    heard = parse_transcription(raw_body, allow_segment_words=True)
    if isinstance(heard, str):
        return Failure(f"malformed response: {heard}", kind="other")
    sentences = split_sentences(strip_markup(scene.body))
    matches = match_scene(sentences, heard)
    lines = [LineTiming(text, *match) for text, match in zip(sentences, matches, strict=True)]
    return SceneTimings(scene.ordinal, hashlib.sha256(wav.data).hexdigest(), lines)


def make_local_http_aligner(environ: Mapping[str, str], directory: str | Path) -> LocalAligner:
    """Loopback-only OpenAI-compatible HTTP ASR aligner factory (`--aligner local-http`), no key."""
    found = find_local_http_asr(environ)
    if isinstance(found, str):
        raise AlignerUnavailable(found)

    def aligner(scene: PlanScene, wav: SceneWav) -> SceneTimings | Failure:
        raw_body = transcribe_local_http(found.base_url, found.model, wav.data)
        if isinstance(raw_body, LocalHttpError):
            message = raw_body.message
            if not found.model_explicit and raw_body.status is not None and 400 <= raw_body.status <= 599:
                message += _ASR_MODEL_HINT
            return Failure(message, kind=raw_body.kind, status=raw_body.status)
        return _align_transcription(scene, wav, raw_body)

    return aligner


class _LocalStarterAligner:
    def __init__(self, server: LocalStarterServer) -> None:
        self._server = server

    def __call__(self, scene: PlanScene, wav: SceneWav) -> SceneTimings | Failure:
        raw_body = transcribe_local_http(self._server.base_url, "whisper-1", wav.data)
        if isinstance(raw_body, LocalHttpError):
            return Failure(raw_body.message, kind=raw_body.kind, status=raw_body.status)
        return _align_transcription(scene, wav, raw_body)

    def close(self) -> None:
        self._server.close()


def check_local_aligner_ready(kind: str, environ: Mapping[str, str]) -> str | None:
    """Read-only readiness check for `local` (`scenevoice-local` ASR) or `local-http` ASR; never spawns a server."""
    if kind == "local":
        probe = probe_local_starter(environ)
        if not probe.installed:
            return (
                probe.message
                or f"`{LOCAL_STARTER_TOOL}` was not found on PATH. Install `{LOCAL_STARTER_TOOL}` and run `{LOCAL_STARTER_TOOL} setup`."
            )
        if not probe.asr_ready:
            return f"Local starter ASR model is not ready; run `{LOCAL_STARTER_TOOL} setup`."
        return None
    found = find_local_http_asr(environ)
    return found if isinstance(found, str) else None


def make_local_starter_aligner(environ: Mapping[str, str], directory: str | Path) -> LocalAligner:
    """On-demand `scenevoice-local serve --mode asr` aligner factory (`--aligner local`), ASR-only readiness."""
    problem = check_local_aligner_ready("local", environ)
    if problem is not None:
        raise AlignerUnavailable(problem)
    server = LocalStarterServer(mode="asr", environ=environ)
    try:
        server.start()
    except LocalStarterError as exc:
        raise AlignerUnavailable(str(exc)) from exc
    return _LocalStarterAligner(server)
