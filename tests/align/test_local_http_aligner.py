"""Unit tests for `make_local_http_aligner`: config errors, segment-word alignment, and error mapping."""

from __future__ import annotations

import hashlib
import json

import pytest

from scenevoice.align.local_aligner import AlignerUnavailable, make_local_http_aligner
from scenevoice.align.scene_timings import SceneTimings
from scenevoice.progress import Failure
from scenevoice.synth import PlanScene, SceneWav
from scenevoice.tools.local_http import LocalHttpError
from scenevoice.tools.settings import (
    LOCAL_HTTP_ASR_MODEL,
    LOCAL_HTTP_ASR_URL,
)

MODEL_HINT = " (set SCENEVOICE_LOCAL_HTTP_ASR_MODEL if your server requires a specific model name)"


def _scene_and_wav() -> tuple[PlanScene, SceneWav]:
    scene = PlanScene(ordinal=1, title="Opening", body="Hello world. Next line.")
    wav = SceneWav(data=b"RIFF\x00\x00\x00\x00WAVEfake", frames=2400)
    return scene, wav


def test_p0_unconfigured_url_raises_aligner_unavailable_without_keys_or_openrouter(tmp_path):
    # P0 + security (key leak, paid call without confirm): missing ASR/TTS URL fails cleanly with setup hint.
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        "OPENROUTER_API_KEY": "sk-or-SENTINEL",
    }
    with pytest.raises(AlignerUnavailable) as exc_info:
        make_local_http_aligner(env, tmp_path)
    msg = str(exc_info.value)
    assert LOCAL_HTTP_ASR_URL in msg
    assert "scenevoice tools set" in msg
    assert "sk-or-SENTINEL" not in msg


def test_p0_invalid_url_raises_aligner_unavailable(tmp_path):
    # P0 + security (loopback-only perimeter): non-loopback ASR URL is rejected at factory setup.
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        LOCAL_HTTP_ASR_URL: "http://example.com:8000",
    }
    with pytest.raises(AlignerUnavailable) as exc_info:
        make_local_http_aligner(env, tmp_path)
    assert "127.0.0.1" in str(exc_info.value)


def test_p0_transcribes_and_aligns_segment_words_into_scene_timings(tmp_path, monkeypatch):
    # P0: transcribes via transcribe_local_http, parses with allow_segment_words=True, and aligns sentences.
    scene, wav = _scene_and_wav()
    calls: list[tuple[str, str, bytes]] = []
    segment_payload = json.dumps(
        {
            "text": "Hello world. Next line.",
            "segments": [
                {
                    "words": [
                        {"word": "Hello", "start": 0.1, "end": 0.3},
                        {"word": "world.", "start": 0.35, "end": 0.6},
                        {"word": "Next", "start": 1.2, "end": 1.4},
                        {"word": "line.", "start": 1.45, "end": 1.8},
                    ]
                }
            ],
        }
    ).encode("utf-8")

    def fake_transcribe(base_url: str, model: str, data: bytes) -> bytes:
        calls.append((base_url, model, data))
        return segment_payload

    monkeypatch.setattr("scenevoice.align.local_aligner.transcribe_local_http", fake_transcribe)
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        LOCAL_HTTP_ASR_URL: "http://127.0.0.1:8123/v1/",
        LOCAL_HTTP_ASR_MODEL: "faster-whisper-small",
    }
    aligner = make_local_http_aligner(env, tmp_path)
    result = aligner(scene, wav)

    assert calls == [("http://127.0.0.1:8123", "faster-whisper-small", wav.data)]
    assert isinstance(result, SceneTimings)
    assert result.ordinal == 1
    assert result.sha256 == hashlib.sha256(wav.data).hexdigest()
    assert [(line.text, line.start_ms) for line in result.lines] == [
        ("Hello world.", 100),
        ("Next line.", 1200),
    ]


def test_p0_local_aligner_strips_markup_before_sentence_matching(tmp_path, monkeypatch):
    # P0: local ASR aligner strips markup from scene.body before sentence splitting/matching and emits clean text.
    scene = PlanScene(
        ordinal=1,
        title="Opening",
        body="{{sigh}} Hello world. {{pause:800ms}} {{whisper}}Next line.{{/whisper}}",
    )
    wav = SceneWav(data=b"RIFF\x00\x00\x00\x00WAVEfake", frames=2400)
    segment_payload = json.dumps(
        {
            "text": "Hello world. Next line.",
            "segments": [
                {
                    "words": [
                        {"word": "Hello", "start": 0.1, "end": 0.3},
                        {"word": "world.", "start": 0.35, "end": 0.6},
                        {"word": "Next", "start": 1.4, "end": 1.6},
                        {"word": "line.", "start": 1.65, "end": 1.9},
                    ]
                }
            ],
        }
    ).encode("utf-8")
    monkeypatch.setattr(
        "scenevoice.align.local_aligner.transcribe_local_http",
        lambda base_url, model, data: segment_payload,
    )
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        LOCAL_HTTP_ASR_URL: "http://127.0.0.1:8123",
    }
    aligner = make_local_http_aligner(env, tmp_path)
    result = aligner(scene, wav)
    assert isinstance(result, SceneTimings)
    assert [(line.text, line.start_ms) for line in result.lines] == [
        ("Hello world.", 100),
        ("Next line.", 1400),
    ]


@pytest.mark.parametrize(
    ("kind", "status", "model_explicit", "expect_hint"),
    [
        pytest.param("provider_down", 503, False, True, id="503-default-model-gets-hint"),
        pytest.param("provider_down", None, False, False, id="connect-error-no-status-no-hint"),
        pytest.param("other", 401, False, True, id="401-stays-other-not-bad-key"),
        pytest.param("other", 429, True, False, id="429-explicit-model-no-hint-not-quota"),
        pytest.param("invalid_input", None, False, False, id="invalid-input-preserves-kind"),
    ],
)
def test_p0_local_http_error_preserves_kind_status_and_model_hint_boundary(
    tmp_path, monkeypatch, kind, status, model_explicit, expect_hint
):
    # P0: LocalHttpError forwards err.kind verbatim (never bad_key/quota/missing_key) and status,
    # appending the model hint only when model is implicit and status is 400..599.
    scene, wav = _scene_and_wav()
    err = LocalHttpError("server error detail", status=status, kind=kind)
    monkeypatch.setattr("scenevoice.align.local_aligner.transcribe_local_http", lambda *a, **k: err)
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        LOCAL_HTTP_ASR_URL: "http://127.0.0.1:8123",
    }
    if model_explicit:
        env[LOCAL_HTTP_ASR_MODEL] = "custom-whisper"

    aligner = make_local_http_aligner(env, tmp_path)
    result = aligner(scene, wav)

    assert isinstance(result, Failure)
    assert result.kind == kind
    assert result.status == status
    assert str(result).startswith("server error detail")
    assert (MODEL_HINT in str(result)) is expect_hint


def test_p1_malformed_transcription_returns_other_failure_with_none_status(tmp_path, monkeypatch):
    # P1: unparseable or wordless 200 bytes return Failure("malformed response: ...", kind="other", status=None).
    scene, wav = _scene_and_wav()
    monkeypatch.setattr(
        "scenevoice.align.local_aligner.transcribe_local_http",
        lambda *a, **k: b'{"text": "no words here"}',
    )
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        LOCAL_HTTP_ASR_URL: "http://127.0.0.1:8123",
    }
    aligner = make_local_http_aligner(env, tmp_path)
    result = aligner(scene, wav)

    assert isinstance(result, Failure)
    assert result.kind == "other"
    assert result.status is None
    assert str(result).startswith("malformed response: ")
