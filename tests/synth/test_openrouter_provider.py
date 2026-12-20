"""OpenRouter TTS provider, registry, limits, hardened transport, and offline synth tests (P0/P1 + security)."""

from __future__ import annotations

import base64
import io
import json
import struct
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from scenevoice.synth import (
    DEEPGRAM,
    ELEVENLABS,
    LOCAL_HTTP,
    LOCAL_STARTER,
    OPENROUTER,
    OPENROUTER_DEFAULT_CHAR_LIMIT,
    OPENROUTER_ENV_NAMES,
    PROVIDERS,
    VOICES,
    PlanScene,
    ProviderError,
    ProviderRequest,
    ResolvedCustomVoice,
    WordAlignment,
    WordTiming,
    check_body_chars,
    check_model,
    check_voice,
    is_openrouter_model_id,
    make_openrouter_provider,
    pcm_to_wav,
    provider_for_model,
    run_synth,
    synth_scenes,
    validate_audio,
    validate_openrouter_custom_voice,
)
from scenevoice.synth.make_openrouter_provider import (
    OPENROUTER_MAX_RESPONSE_BYTES,
    OPENROUTER_SPEECH_URL,
    _openrouter_post_with,
    build_openrouter_request,
    parse_openrouter_response,
)

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "openrouter"
SYNTHETIC_PCM = (FIXTURES_DIR / "tts_synthetic_24k_mono.pcm").read_bytes()
SYNTHETIC_CASES = json.loads((FIXTURES_DIR / "tts_synthetic_cases.json").read_text(encoding="utf-8"))
OBSERVED_WORDS_FIXTURE = json.loads(
    (FIXTURES_DIR / "fish_s3_pro_free_words_observed_2026-12-12.json").read_text(encoding="utf-8")
)
OBSERVED_PCM_FIXTURE = json.loads(
    (FIXTURES_DIR / "fish_s3_pro_free_pcm_observed_2026-12-12.json").read_text(encoding="utf-8")
)
ERROR_400_BODY = (FIXTURES_DIR / "error_400.json").read_bytes()
ERROR_401_BODY = (FIXTURES_DIR / "error_401.json").read_bytes()

GEMINI_FLASH = "google/gemini-3.8-flash-tts"
GEMINI_LITE = "google/gemini-3.8-flash-lite-tts"
CUSTOM_MODEL = "openai/gpt-audio-mini"


# --- Registry, model matching, voice & body limits (P0/P1) ---


def test_p0_openrouter_spec_and_registry_order():
    # P0: OPENROUTER is registered first in PROVIDERS with curated Gemini presets, 30 voices, Leda default, and OPENROUTER_API_KEY.
    assert PROVIDERS == (OPENROUTER, DEEPGRAM, ELEVENLABS, LOCAL_STARTER, LOCAL_HTTP)
    assert OPENROUTER.id == "openrouter"
    assert OPENROUTER.display_name == "OpenRouter"
    assert OPENROUTER.models == (GEMINI_FLASH, GEMINI_LITE, "fish-audio/s3-pro")
    assert OPENROUTER.voices is None
    assert OPENROUTER.voices_by_model == {GEMINI_FLASH: VOICES, GEMINI_LITE: VOICES}
    assert OPENROUTER.default_voices_by_model == {GEMINI_FLASH: "Leda", GEMINI_LITE: "Leda"}
    assert OPENROUTER.voice_error == "voice must be one of the 30 prebuilt Gemini voices (see docs/cli.md)"
    assert OPENROUTER.accepts_instruction is True
    assert OPENROUTER.env_names == ("OPENROUTER_API_KEY",) == OPENROUTER_ENV_NAMES
    assert OPENROUTER.secret_env_name == "OPENROUTER_API_KEY"
    assert OPENROUTER.matches_model is is_openrouter_model_id
    assert OPENROUTER.factory is make_openrouter_provider


def test_p0_static_voices_for_and_voices_for_scoped_by_model():
    # P0: static_voices_for returns the 30 Gemini voices for presets and None for custom slugs or None.
    assert OPENROUTER.static_voices_for(GEMINI_FLASH) == VOICES
    assert OPENROUTER.static_voices_for(GEMINI_LITE) == VOICES
    assert OPENROUTER.static_voices_for(CUSTOM_MODEL) is None
    assert OPENROUTER.static_voices_for(None) is None
    assert OPENROUTER.voices_for({}, model=GEMINI_FLASH) == VOICES
    assert OPENROUTER.voices_for({}, model=CUSTOM_MODEL) is None


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        (GEMINI_FLASH, True),
        ("openai/gpt-audio-mini", True),
        ("provider_1.a-b/model_2.c:free", True),
        ("gemini-3.8-flash-tts", False),
        ("", False),
        ("a/b/c", False),
        ("../evil", False),
        ("a..b/model", False),
        ("author/..", False),
        ("author/mod..el", False),
        ("author/model\n", False),
        ("author/model with space", False),
    ],
)
def test_p0_is_openrouter_model_id_and_provider_lookup(model, expected):
    # P0: single-slash author/slug without '..' or control/whitespace chars resolves to OPENROUTER; invalid slugs fail.
    assert is_openrouter_model_id(model) is expected
    if expected:
        assert provider_for_model(model) is OPENROUTER
        assert check_model(model) is None
    else:
        assert provider_for_model(model) is None
        assert check_model(model) is not None


def test_p0_openrouter_body_limit_bytes_for_presets_and_chars_for_custom():
    # P0: Gemini presets enforce 8000 UTF-8 bytes; custom OpenRouter slugs enforce 10000 chars without KeyError.
    assert OPENROUTER_DEFAULT_CHAR_LIMIT == 10000
    # 3000 3-byte UTF-8 chars = 9000 bytes (> 8000 bytes) but only 3000 chars (<= 10000 chars).
    utf8_scene = [PlanScene(1, "t", "\u20ac" * 3000)]
    preset_violation = OPENROUTER.check_body_limit(utf8_scene, GEMINI_FLASH)
    assert preset_violation is not None and "8000 UTF-8 bytes" in preset_violation.message
    assert OPENROUTER.check_body_limit(utf8_scene, CUSTOM_MODEL) is None

    long_scene = [PlanScene(1, "t", "a" * 10001)]
    custom_violation = OPENROUTER.check_body_limit(long_scene, CUSTOM_MODEL)
    assert custom_violation is not None and "10000 characters" in custom_violation.message

    # check_body_chars keeps KeyError when default_limit is None and model is unknown.
    with pytest.raises(KeyError):
        check_body_chars(long_scene, CUSTOM_MODEL)


def test_p1_check_voice_none_rejects_control_chars_and_preserves_valid_raw_string():
    # P1: free-form voice check rejects ASCII/Unicode control chars while accepting non-blank raw strings.
    assert check_voice("  alloy  ", None) is None
    for bad in ("alloy\x00", "alloy\n", "alloy\x7f", "alloy\u0085", "alloy\u200b"):
        violation = check_voice(bad, None)
        assert violation is not None and "control" in violation.message


# --- Request building (P0) ---


def test_p0_build_openrouter_request_payload_headers_and_instruction_omission():
    # P0: POST https://openrouter.ai/api/v1/audio/speech with Bearer auth, response_format=pcm, optional instructions, no language.
    assert OPENROUTER_SPEECH_URL == "https://openrouter.ai/api/v1/audio/speech"

    url, headers, body = build_openrouter_request(
        "sk-or-test", GEMINI_FLASH, ProviderRequest("Hello world", None, None, "Leda", None)
    )
    assert url == "https://openrouter.ai/api/v1/audio/speech"
    assert headers["Authorization"] == "Bearer sk-or-test"
    assert headers["Content-Type"] == "application/json"
    parsed = json.loads(body.decode("utf-8"))
    assert parsed == {
        "model": GEMINI_FLASH,
        "input": "Hello world",
        "voice": "Leda",
        "response_format": "pcm",
    }
    assert "instructions" not in parsed
    assert "language" not in parsed

    _, _, body_with_inst = build_openrouter_request(
        "sk-or-test", GEMINI_FLASH, ProviderRequest("Hello", None, None, "Leda", "Warm and calm")
    )
    parsed_with_inst = json.loads(body_with_inst.decode("utf-8"))
    assert parsed_with_inst["instructions"] == "Warm and calm"
    assert "language" not in parsed_with_inst


# --- PCM response parsing & 24 kHz mono WAV invariant (P0) ---


def test_p0_parse_openrouter_response_fast_path_24k_mono_bit_exact():
    # P0: 24 kHz mono PCM (including default omitted params) wraps bit-exact via pcm_to_wav and passes validate_audio.
    for ct in ("audio/pcm", "audio/pcm;rate=24000;channels=1", "AUDIO/PCM ; Rate=24000 ; Channels=1"):
        audio = parse_openrouter_response(ct, SYNTHETIC_PCM)
        assert audio.mime_type == "audio/wav"
        assert audio.wav == pcm_to_wav(SYNTHETIC_PCM, sample_rate=24000)
        assert validate_audio(audio) is None


def test_p0_parse_openrouter_response_resamples_stereo_48k_without_ceiling():
    # P0: non-24kHz or stereo PCM converts to 24 kHz mono WAV cleanly with NO -1 dBFS ceiling (pure format conversion).
    # Create 480 stereo frames (10 ms at 48 kHz) of a full-scale +32767 DC/step signal to verify no -1 dBFS attenuation.
    stereo_frames = 480
    stereo_pcm = struct.pack("<hh", 32767, 32767) * stereo_frames
    audio = parse_openrouter_response("AUDIO/PCM ; Rate=48000 ; Channels=2", stereo_pcm)
    assert audio.mime_type == "audio/wav"
    assert validate_audio(audio) is None
    # Verify output is 240 frames (10 ms at 24 kHz) and peak is NOT attenuated to -1 dBFS (~29204).
    raw_out = audio.wav[44:]
    samples = np.frombuffer(raw_out, dtype="<i2")
    assert len(samples) == 240
    assert int(np.max(samples)) > 31500


@pytest.mark.parametrize(
    ("content_type", "body"),
    [
        ("application/json", SYNTHETIC_CASES["errors"]["200_json"].encode("utf-8")),
        ("text/html", b"<html>nope</html>"),
        ("audio/mpeg", b"\xff\xfb\x90\x00"),
        (None, SYNTHETIC_PCM),
        ("", SYNTHETIC_PCM),
        ("audio/pcm", b""),
        ("audio/pcm;rate=4000", SYNTHETIC_PCM),
        ("audio/pcm;rate=384000", SYNTHETIC_PCM),
        ("audio/pcm;rate=abc", SYNTHETIC_PCM),
        ("audio/pcm;channels=3", SYNTHETIC_PCM),
        ("audio/pcm;channels=0", SYNTHETIC_PCM),
        ("audio/pcm;rate=24000;channels=1", b"\x00\x01\x02"),
        ("audio/pcm;rate=24000;channels=2", b"\x00\x01"),
    ],
)
def test_p0_parse_openrouter_response_rejects_invalid_headers_and_pcm(content_type, body):
    # P0: reject non-audio/pcm HTTP 200, empty body, out-of-range rate/channels, and unaligned PCM bytes.
    with pytest.raises(ProviderError) as exc_info:
        parse_openrouter_response(content_type, body)
    assert exc_info.value.kind == "other"


def test_p0_parse_openrouter_response_rejects_projected_frames_over_cap():
    # P0: reject PCM whose projected 24 kHz frame count exceeds 43,200,000 (30 min cap).
    # At 8000 Hz mono, 14,400,001 frames (28,800,002 bytes) projects to 43,200,003 frames > 43,200,000.
    over_cap_pcm = b"\x00\x00" * 14_400_001
    with pytest.raises(ProviderError) as exc_info:
        parse_openrouter_response("audio/pcm;rate=8000;channels=1", over_cap_pcm)
    assert "frame" in str(exc_info.value).lower() or "limit" in str(exc_info.value).lower()
    assert exc_info.value.kind == "other"


# --- Hardened HTTP transport & security (P0 + key leak) ---


class _FakeResponse:
    def __init__(self, status: int, content_type: str | None, chunks: list[bytes]) -> None:
        self.status = status
        self.headers = {"Content-Type": content_type} if content_type is not None else {}
        self._chunks = list(chunks)
        self.read_calls = 0
        self.unbounded_read_called = False

    def read(self, amt: int = -1) -> bytes:
        self.read_calls += 1
        if amt < 0:
            self.unbounded_read_called = True
        if not self._chunks:
            return b""
        chunk = self._chunks.pop(0)
        if amt >= 0 and len(chunk) > amt:
            self._chunks.insert(0, chunk[amt:])
            return chunk[:amt]
        return chunk

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_security_key_leak_openrouter_rejects_3xx_redirect_without_following():
    # Security (key leak): 3xx redirect must be rejected immediately without following so Authorization is never forwarded.
    from scenevoice.synth.make_openrouter_provider import _NoRedirectHandler

    handler = _NoRedirectHandler()
    req = urllib.request.Request(
        OPENROUTER_SPEECH_URL,
        data=b"{}",
        headers={"Authorization": "Bearer sk-or-secret-redirect-test"},
        method="POST",
    )
    # Positive control: verify the handler is an HTTPRedirectHandler and rejects 302.
    assert isinstance(handler, urllib.request.HTTPRedirectHandler)
    with pytest.raises(Exception) as exc_info:
        handler.redirect_request(req, io.BytesIO(), 302, "Found", {}, "https://evil.example/steal")
    assert "302" in str(exc_info.value)

    # Also verify _openrouter_post_with turns a 3xx redirect into ProviderError(status=302, kind="other").
    def redirect_opener(request: urllib.request.Request, timeout: float) -> Any:
        handler.redirect_request(request, io.BytesIO(), 302, "Found", {}, "https://evil.example/steal")

    with pytest.raises(ProviderError) as post_exc:
        _openrouter_post_with(
            OPENROUTER_SPEECH_URL,
            {"Authorization": "Bearer sk-or-secret-redirect-test"},
            b"{}",
            10.0,
            opener=redirect_opener,
        )
    assert post_exc.value.status == 302
    assert post_exc.value.kind == "other"
    assert "sk-or-secret-redirect-test" not in str(post_exc.value)


def test_p0_openrouter_bounded_streaming_read_stops_at_64_mib():
    # P0: response streaming cap is 64 MiB and fails fast without calling unbounded read().
    assert OPENROUTER_MAX_RESPONSE_BYTES == 64 * 1024 * 1024

    # Positive control: exact cap succeeds (tested with small max_bytes override for speed).
    ok_resp = _FakeResponse(200, "audio/pcm", [b"abcd", b"efgh"])
    ct, data = _openrouter_post_with(
        OPENROUTER_SPEECH_URL,
        {},
        b"{}",
        10.0,
        opener=lambda req, timeout: ok_resp,
        max_bytes=8,
    )
    assert ct == "audio/pcm" and data == b"abcdefgh"
    assert ok_resp.unbounded_read_called is False

    # Over-cap: 9 bytes with max_bytes=8 fails fast without reading trailing chunks.
    huge_resp = _FakeResponse(200, "audio/pcm", [b"abcd", b"efgh", b"i", b"NEVER_READ"])
    with pytest.raises(ProviderError) as exc_info:
        _openrouter_post_with(
            OPENROUTER_SPEECH_URL,
            {},
            b"{}",
            10.0,
            opener=lambda req, timeout: huge_resp,
            max_bytes=8,
        )
    assert huge_resp.unbounded_read_called is False
    assert b"NEVER_READ" in huge_resp._chunks  # stopped reading as soon as cap exceeded
    assert exc_info.value.kind == "other"


def test_security_key_leak_redacts_raw_and_stripped_key_straddling_http_error_excerpt():
    # Security (key leak): raw key (with whitespace) and stripped key are redacted even when straddling the 500-char excerpt cut.
    raw_key = "  sk-or-v1-straddler-secret-0123456789  "
    stripped = raw_key.strip()
    # Place stripped key starting at char 490 so it straddles the 500-char excerpt boundary.
    err_body = ("x" * 490 + stripped + " tail").encode("utf-8")

    def opener(request: urllib.request.Request, timeout: float) -> Any:
        raise urllib.error.HTTPError(
            OPENROUTER_SPEECH_URL, 401, "Unauthorized", {}, io.BytesIO(err_body)
        )

    with pytest.raises(ProviderError) as exc_info:
        _openrouter_post_with(
            OPENROUTER_SPEECH_URL,
            {"Authorization": f"Bearer {stripped}"},
            b"{}",
            10.0,
            opener=opener,
            extra_secrets=(raw_key,),
        )
    msg = str(exc_info.value)
    assert stripped not in msg
    assert "sk-or-v1-straddler" not in msg
    assert "[redacted]" in msg
    assert exc_info.value.status == 401
    assert exc_info.value.kind == "bad_key"


def test_security_key_leak_redacts_key_in_transport_urlerror_and_oserror():
    # Security (key leak): URLError and OSError messages must redact raw and stripped API keys before truncation.
    raw_key = " sk-or-v1-transport-secret-9876543210 "
    stripped = raw_key.strip()

    for exc_factory in (
        lambda: urllib.error.URLError("x" * 190 + stripped + " end"),
        lambda: OSError("y" * 190 + raw_key + " end"),
    ):
        with pytest.raises(ProviderError) as exc_info:
            _openrouter_post_with(
                OPENROUTER_SPEECH_URL,
                {"Authorization": f"Bearer {stripped}"},
                b"{}",
                10.0,
                opener=lambda req, timeout, _f=exc_factory: (_ for _ in ()).throw(_f()),
                extra_secrets=(raw_key,),
            )
        msg = str(exc_info.value)
        assert stripped not in msg
        assert "sk-or-v1-transport" not in msg
        assert "[redacted]" in msg
        assert exc_info.value.transport is True
        assert exc_info.value.kind == "provider_down"


@pytest.mark.parametrize(
    ("status", "body", "expected_kind"),
    [
        (401, ERROR_401_BODY, "bad_key"),
        (403, b'{"error":{"message":"Forbidden"}}', "bad_key"),
        (402, SYNTHETIC_CASES["errors"]["402"].encode("utf-8"), "quota"),
        (429, SYNTHETIC_CASES["errors"]["429"].encode("utf-8"), "quota"),
        (500, SYNTHETIC_CASES["errors"]["500"].encode("utf-8"), "provider_down"),
        (400, ERROR_400_BODY, "other"),
    ],
)
def test_p0_openrouter_http_error_classification(status, body, expected_kind):
    # P0: OpenRouter ProviderError attaches failure_kind("openrouter", status) so 402 -> quota, 401/403 -> bad_key, etc.
    def opener(request: urllib.request.Request, timeout: float) -> Any:
        raise urllib.error.HTTPError(
            OPENROUTER_SPEECH_URL, status, "Error", {}, io.BytesIO(body)
        )

    with pytest.raises(ProviderError) as exc_info:
        _openrouter_post_with(
            OPENROUTER_SPEECH_URL,
            {"Authorization": "Bearer sk-or-test"},
            b"{}",
            10.0,
            opener=opener,
        )
    assert exc_info.value.status == status
    assert exc_info.value.kind == expected_kind


# --- End-to-end offline run_synth (P0) ---


@pytest.mark.parametrize(
    ("model", "voice", "instruction"),
    [
        (GEMINI_FLASH, "Leda", "Speak warmly."),
        (CUSTOM_MODEL, "alloy", None),
    ],
)
def test_p0_run_synth_openrouter_end_to_end_and_scene_regen(tmp_path, model, voice, instruction):
    # P0: offline run_synth with curated preset and custom author/slug writes 6-field synth_record.json and supports --scene N regen.
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "scenes": [
                    {"ordinal": 1, "title": "One", "body": "First scene."},
                    {"ordinal": 2, "title": "Two", "body": "Second scene."},
                ]
            }
        ),
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    seen_payloads: list[dict[str, Any]] = []

    def fake_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        assert url == OPENROUTER_SPEECH_URL
        assert headers["Authorization"] == "Bearer sk-or-offline"
        seen_payloads.append(json.loads(body.decode("utf-8")))
        return ("audio/pcm;rate=24000;channels=1", SYNTHETIC_PCM)

    def factory(env: dict[str, str], m: str):
        return make_openrouter_provider(env, m, post=fake_post)

    err = io.StringIO()
    code = run_synth(
        plan,
        None,
        {"OPENROUTER_API_KEY": "sk-or-offline"},
        tmp_path / "missing.env",
        out_dir,
        voice,
        model,
        instruction,
        factory,
        err,
    )
    assert code == 0, err.getvalue()
    assert len(seen_payloads) == 2
    assert (out_dir / "audio" / "001.wav").exists()
    assert (out_dir / "audio" / "002.wav").exists()

    record = json.loads((out_dir / "synth_record.json").read_text(encoding="utf-8"))
    assert len(record["scenes"]) == 2
    entry = record["scenes"][0]
    assert set(entry.keys()) == {"ordinal", "sha256", "voice", "model", "instruction", "alignment"}
    assert entry["model"] == model
    assert entry["voice"] == voice
    assert entry["instruction"] == instruction

    # Scene 2 regeneration succeeds with matching settings.
    err2 = io.StringIO()
    code2 = run_synth(
        plan,
        None,
        {"OPENROUTER_API_KEY": "sk-or-offline"},
        tmp_path / "missing.env",
        out_dir,
        voice,
        model,
        instruction,
        factory,
        err2,
        scene=2,
    )
    assert code2 == 0, err2.getvalue()
    assert len(seen_payloads) == 3

    # Scene 2 regeneration with mismatched voice is refused.
    err3 = io.StringIO()
    code3 = run_synth(
        plan,
        None,
        {"OPENROUTER_API_KEY": "sk-or-offline"},
        tmp_path / "missing.env",
        out_dir,
        "Kore" if voice != "Kore" else "Puck",
        model,
        instruction,
        factory,
        err3,
        scene=2,
    )
    assert code3 == 1
    assert "mismatch" in err3.getvalue().lower() or "recorded" in err3.getvalue().lower()


# --- Word timestamps (timestamp_granularities), JSON decoding, fallback & latch-off (P0/P1) ---


def test_p0_build_openrouter_request_includes_timestamp_granularities_only_when_wanted():
    # P0: build_openrouter_request sends timestamp_granularities=['word'] iff want_timestamps=True.
    _, _, body_off = build_openrouter_request(
        "sk-or-test", GEMINI_FLASH, ProviderRequest("Hello", None, None, "Leda", None, want_timestamps=False)
    )
    assert "timestamp_granularities" not in json.loads(body_off.decode("utf-8"))

    _, _, body_on = build_openrouter_request(
        "sk-or-test", GEMINI_FLASH, ProviderRequest("Hello", None, None, "Leda", None, want_timestamps=True)
    )
    assert json.loads(body_on.decode("utf-8"))["timestamp_granularities"] == ["word"]


def test_p0_synth_scenes_sets_want_timestamps_true(tmp_path):
    # P0: synth_scenes sets want_timestamps=True on every ProviderRequest (speak keeps it False).
    seen: list[ProviderRequest] = []
    (tmp_path / "audio").mkdir()
    scene = PlanScene(1, "One", "Hello world.")

    def provider(req: ProviderRequest):
        seen.append(req)
        return parse_openrouter_response("audio/pcm;rate=24000;channels=1", SYNTHETIC_PCM)

    err = synth_scenes([scene], None, "Leda", tmp_path, provider, lambda _m: None, plan=[scene])
    assert err is None
    assert len(seen) == 1
    assert seen[0].want_timestamps is True


def test_p0_parse_openrouter_json_words_decodes_observed_shape_and_clamps():
    # P0: 200 application/json (with charset param) + want_timestamps=True decodes base64 PCM + words into WAV + clamped WordAlignment.
    # Positive unclamped control: >= 2.24 s of synthetic 44.1 kHz mono PCM (2.5 s = 110250 frames).
    long_pcm = b"\x00\x00" * (44100 * 5 // 2)
    payload = dict(OBSERVED_WORDS_FIXTURE["response"])
    payload["audio"] = base64.b64encode(long_pcm).decode("ascii")
    payload["words"] = [
        {**w, "confidence": 0.99} for w in OBSERVED_WORDS_FIXTURE["response"]["words"]
    ]
    body_text = OBSERVED_WORDS_FIXTURE["request"]["input"]
    audio = parse_openrouter_response(
        "application/json; charset=utf-8",
        json.dumps(payload).encode("utf-8"),
        want_timestamps=True,
        text=body_text,
    )
    assert audio.mime_type == "audio/wav"
    assert validate_audio(audio) is None
    assert audio.alignment == WordAlignment(
        text=body_text,
        words=(
            WordTiming("Hello", 0.0, 0.4),
            WordTiming("from", 0.4, 0.64),
            WordTiming("SceneVoice", 0.64, 1.44),
            WordTiming("live", 1.44, 1.84),
            WordTiming("probe", 1.84, 2.24),
        ),
    )

    # Clamping control: short 0.5 s PCM clamps both start and end to [0.0, duration].
    short_pcm = b"\x00\x00" * 12000  # 0.5 s at 24 kHz mono
    short_payload = {
        "audio": base64.b64encode(short_pcm).decode("ascii"),
        "media_type": "audio/pcm;rate=24000;channels=1",
        "words": [
            {"text": "Hello", "start": 0.0, "end": 0.4},
            {"text": "probe", "start": 1.84, "end": 2.24},
        ],
    }
    clamped = parse_openrouter_response(
        "application/json",
        json.dumps(short_payload).encode("utf-8"),
        want_timestamps=True,
        text="Hello probe.",
    )
    assert clamped.alignment == WordAlignment(
        text="Hello probe.",
        words=(
            WordTiming("Hello", 0.0, 0.4),
            WordTiming("probe", 0.5, 0.5),
        ),
    )


def test_p0_parse_openrouter_raw_pcm_succeeds_with_none_alignment_when_timestamps_wanted():
    # P0: 200 audio/pcm when want_timestamps=True succeeds with valid WAV and alignment=None.
    raw_pcm = base64.b64decode(OBSERVED_PCM_FIXTURE["audio_b64"])
    audio = parse_openrouter_response(
        OBSERVED_PCM_FIXTURE["content_type"],
        raw_pcm,
        want_timestamps=True,
        text=OBSERVED_PCM_FIXTURE["request"]["input"],
    )
    assert audio.mime_type == "audio/wav"
    assert validate_audio(audio) is None
    assert audio.alignment is None


@pytest.mark.parametrize(
    "raw_body",
    [
        pytest.param(b"{not json", id="invalid-json"),
        pytest.param(b"[]", id="non-object-json"),
        pytest.param(
            json.dumps({"audio": "!!!not-base64!!!", "media_type": "audio/pcm;rate=24000;channels=1", "words": []}).encode(),
            id="invalid-base64",
        ),
        pytest.param(
            json.dumps({"audio": base64.b64encode(SYNTHETIC_PCM).decode(), "media_type": "audio/mpeg", "words": []}).encode(),
            id="non-pcm-media-type",
        ),
        pytest.param(
            json.dumps({"audio": "", "media_type": "audio/pcm;rate=24000;channels=1", "words": []}).encode(),
            id="empty-pcm",
        ),
        pytest.param(
            json.dumps({"audio": base64.b64encode(b"\x00\x01\x02").decode(), "media_type": "audio/pcm;rate=24000;channels=1", "words": []}).encode(),
            id="unaligned-pcm",
        ),
    ],
)
def test_p0_parse_openrouter_json_strict_audio_validation_raises(raw_body):
    # P0: 200 application/json with invalid JSON, base64, media_type, empty, or unaligned PCM raises ProviderError.
    with pytest.raises(ProviderError) as exc_info:
        parse_openrouter_response("application/json", raw_body, want_timestamps=True, text="Hi.")
    assert exc_info.value.kind == "other"


@pytest.mark.parametrize(
    ("words_value", "body_text"),
    [
        pytest.param(None, "Hello.", id="missing-words"),
        pytest.param([], "Hello.", id="empty-words"),
        pytest.param("not-a-list", "Hello.", id="non-list-words"),
        pytest.param(["not-a-dict"], "Hello.", id="non-dict-entry"),
        pytest.param([{"text": 123, "start": 0.0, "end": 0.1}], "Hello.", id="non-string-text"),
        pytest.param([{"text": "Hello\ud800", "start": 0.0, "end": 0.1}], "Hello.", id="unencodable-utf8-surrogate"),
        pytest.param([{"text": "Hello", "start": True, "end": 0.1}], "Hello.", id="bool-start"),
        pytest.param([{"text": "Hello", "start": -0.1, "end": 0.1}], "Hello.", id="negative-start"),
        pytest.param([{"text": "Hello", "start": 0.2, "end": 0.1}], "Hello.", id="end-before-start"),
        pytest.param(
            [{"text": "One", "start": 0.2, "end": 0.3}, {"text": "Two", "start": 0.1, "end": 0.4}],
            "One Two.",
            id="decreasing-start",
        ),
        pytest.param([{"text": "...", "start": 0.0, "end": 0.1}], "Hello.", id="zero-tokens"),
        pytest.param([{"text": "Hello", "start": 0.0, "end": 0.1}], None, id="missing-request-text"),
        pytest.param([{"text": "Hello", "start": 0.0, "end": 0.1}], "   ", id="blank-request-text"),
    ],
)
def test_p1_parse_openrouter_json_malformed_words_degrades_to_none_alignment(words_value, body_text):
    # P1: malformed/missing/unencodable words in 200 application/json keeps valid WAV and records alignment=None.
    doc: dict[str, Any] = {
        "audio": base64.b64encode(SYNTHETIC_PCM).decode("ascii"),
        "media_type": "audio/pcm;rate=24000;channels=1",
    }
    if words_value is not None:
        doc["words"] = words_value
    raw = json.dumps(doc, ensure_ascii=True).encode("utf-8")
    audio = parse_openrouter_response("application/json", raw, want_timestamps=True, text=body_text)
    assert audio.mime_type == "audio/wav"
    assert validate_audio(audio) is None
    assert audio.alignment is None


def test_p1_parse_openrouter_json_nonfinite_word_time_degrades_to_none():
    # P1: non-finite word timing (NaN/Infinity) in 200 application/json degrades to alignment=None while keeping WAV.
    b64 = base64.b64encode(SYNTHETIC_PCM).decode("ascii")
    raw = (
        f'{{"audio":"{b64}","media_type":"audio/pcm;rate=24000;channels=1",'
        f'"words":[{{"text":"Hello","start":0.0,"end":NaN}}]}}'
    ).encode()
    audio = parse_openrouter_response("application/json", raw, want_timestamps=True, text="Hello.")
    assert audio.mime_type == "audio/wav"
    assert validate_audio(audio) is None
    assert audio.alignment is None


@pytest.mark.parametrize("status", [400, 404, 422])
def test_p0_openrouter_retries_once_without_timestamps_and_latches_off_on_400_404_422(status):
    # P0: 400/404/422 with want_timestamps=True retries once without timestamp_granularities and latches off for scenes 2..N.
    seen_payloads: list[dict[str, Any]] = []

    def fake_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        payload = json.loads(body.decode("utf-8"))
        seen_payloads.append(payload)
        if "timestamp_granularities" in payload:
            raise ProviderError(f"HTTP {status} unsupported timestamp_granularities", status=status)
        return ("audio/pcm;rate=24000;channels=1", SYNTHETIC_PCM)

    provider = make_openrouter_provider({"OPENROUTER_API_KEY": "sk-or-test"}, GEMINI_FLASH, post=fake_post)
    a1 = provider(ProviderRequest("Scene one.", None, None, "Leda", None, want_timestamps=True))
    a2 = provider(ProviderRequest("Scene two.", None, None, "Leda", None, want_timestamps=True))

    assert a1.alignment is None and a2.alignment is None
    assert len(seen_payloads) == 3
    assert seen_payloads[0]["timestamp_granularities"] == ["word"]
    assert "timestamp_granularities" not in seen_payloads[1]
    assert "timestamp_granularities" not in seen_payloads[2]


def test_p0_openrouter_retry_surfaces_retry_error_and_rejects_json_on_retry_or_latched():
    # P0: retry failure surfaces retry's error with secret redaction; 200 application/json stays fail-closed on retry and after latch-off.
    secret = "sk-or-retry-secret-999"
    calls = 0

    def failing_retry_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ProviderError("HTTP 400 unsupported", status=400)
        raise ProviderError(f"HTTP 400 still bad with {secret}", status=400)

    provider = make_openrouter_provider({"OPENROUTER_API_KEY": secret}, GEMINI_FLASH, post=failing_retry_post)
    with pytest.raises(ProviderError) as exc_info:
        provider(ProviderRequest("Scene one.", None, None, "Leda", None, want_timestamps=True))
    assert calls == 2
    assert "still bad" in str(exc_info.value)
    assert secret not in str(exc_info.value)

    # 200 application/json on retry must stay fail-closed.
    json_calls = 0

    def json_on_retry_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        nonlocal json_calls
        json_calls += 1
        if json_calls == 1:
            raise ProviderError("HTTP 422 unsupported", status=422)
        return ("application/json", json.dumps(OBSERVED_WORDS_FIXTURE["response"]).encode("utf-8"))

    provider2 = make_openrouter_provider({"OPENROUTER_API_KEY": "sk-or-test"}, GEMINI_FLASH, post=json_on_retry_post)
    with pytest.raises(ProviderError) as exc_info2:
        provider2(ProviderRequest("Scene one.", None, None, "Leda", None, want_timestamps=True))
    assert json_calls == 2
    assert exc_info2.value.kind == "other"


@pytest.mark.parametrize(
    ("status", "transport"),
    [
        pytest.param(401, False, id="401-unauthorized"),
        pytest.param(402, False, id="402-quota"),
        pytest.param(403, False, id="403-forbidden"),
        pytest.param(429, False, id="429-rate-limit"),
        pytest.param(500, False, id="500-server-error"),
        pytest.param(None, True, id="transport-error"),
    ],
)
def test_p0_openrouter_double_charge_guard_never_retries_non_400_404_422_or_transport(status, transport):
    # P0 (double-charge guard): 401/402/403/429/5xx and transport errors NEVER retry even when want_timestamps=True.
    calls = 0

    def fake_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        nonlocal calls
        calls += 1
        raise ProviderError("upstream error", status=status, transport=transport)

    provider = make_openrouter_provider({"OPENROUTER_API_KEY": "sk-or-test"}, GEMINI_FLASH, post=fake_post)
    with pytest.raises(ProviderError) as exc_info:
        provider(ProviderRequest("Hello.", None, None, "Leda", None, want_timestamps=True))
    assert calls == 1
    assert exc_info.value.status == status
    assert exc_info.value.transport is transport


# --- Voice cloning (input_references, voice omission, offline caps, pre-encoding) (P0) ---


FISH_S3_PRO = "fish-audio/s3-pro"
_SAMPLE_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "


def _custom_voice(
    wav_bytes: bytes = _SAMPLE_WAV,
    transcript: str | None = "  Hello reference.  ",
    slug: str = "alice",
) -> ResolvedCustomVoice:
    return ResolvedCustomVoice(slug=slug, wav_bytes=wav_bytes, sha256="0" * 64, transcript=transcript)


def test_p0_build_openrouter_request_custom_voice_and_input_references_precedence():
    # P0: build_openrouter_request precedence: input_references wins over custom_voice (without re-encoding);
    # custom_voice encodes input_audio + optional stripped text and omits voice; both None keeps voice.
    req = ProviderRequest("Speak this.", None, None, "custom:alice", None)
    cv = _custom_voice()
    expected_b64 = base64.b64encode(_SAMPLE_WAV).decode("ascii")

    # 1. custom_voice with non-blank transcript -> input_audio + stripped text, voice omitted.
    _, _, body_with_text = build_openrouter_request("sk-or-test", FISH_S3_PRO, req, custom_voice=cv)
    parsed_with_text = json.loads(body_with_text.decode("utf-8"))
    assert "voice" not in parsed_with_text
    assert parsed_with_text["input_references"] == [
        {
            "type": "input_audio",
            "input_audio": {"data": f"data:audio/wav;base64,{expected_b64}", "format": "wav"},
        },
        {"type": "text", "text": "Hello reference."},
    ]

    # 2. custom_voice with None or whitespace-only transcript -> input_audio only, voice omitted.
    for blank_transcript in (None, "   \t\n "):
        _, _, body_no_text = build_openrouter_request(
            "sk-or-test", FISH_S3_PRO, req, custom_voice=_custom_voice(transcript=blank_transcript)
        )
        parsed_no_text = json.loads(body_no_text.decode("utf-8"))
        assert "voice" not in parsed_no_text
        assert parsed_no_text["input_references"] == [
            {
                "type": "input_audio",
                "input_audio": {"data": f"data:audio/wav;base64,{expected_b64}", "format": "wav"},
            }
        ]

    # 3. Pre-encoded input_references takes precedence over custom_voice and omits voice.
    pre_encoded = [
        {
            "type": "input_audio",
            "input_audio": {"data": "data:audio/wav;base64,QUJD", "format": "wav"},
        }
    ]
    _, _, body_pre = build_openrouter_request(
        "sk-or-test", FISH_S3_PRO, req, custom_voice=cv, input_references=pre_encoded
    )
    parsed_pre = json.loads(body_pre.decode("utf-8"))
    assert "voice" not in parsed_pre
    assert parsed_pre["input_references"] == pre_encoded

    # 4. Both None -> keeps voice and omits input_references.
    _, _, body_plain = build_openrouter_request(
        "sk-or-test", GEMINI_FLASH, ProviderRequest("Speak this.", None, None, "Leda", None)
    )
    parsed_plain = json.loads(body_plain.decode("utf-8"))
    assert parsed_plain["voice"] == "Leda"
    assert "input_references" not in parsed_plain


@pytest.mark.parametrize(
    "bad_refs",
    [
        pytest.param([], id="empty-list"),
        pytest.param(
            [{"type": "input_audio", "input_audio": {"data": "", "format": "wav"}}],
            id="empty-audio-data",
        ),
        pytest.param(
            [{"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64,", "format": "wav"}}],
            id="prefix-only-audio-data",
        ),
        pytest.param(
            [
                {
                    "type": "input_audio",
                    "input_audio": {"data": "data:audio/wav;base64," + ("A" * (20 * 1024 * 1024)), "format": "wav"},
                }
            ],
            id="over-20mib-data-uri",
        ),
        pytest.param(
            [
                {"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64,QUJD", "format": "wav"}},
                {"type": "text", "text": "x" * 10_001},
            ],
            id="over-10000-char-text",
        ),
    ],
)
def test_p0_build_openrouter_request_rejects_invalid_pre_encoded_input_references(bad_refs, monkeypatch):
    # P0: invalid/empty/over-cap pre-encoded input_references raises ProviderError(kind='invalid_input')
    # even when a valid custom_voice is also passed, without calling base64.b64encode.
    req = ProviderRequest("Speak.", None, None, "custom:alice", None)
    valid_cv = _custom_voice()

    def _forbid_encode(_data: bytes) -> bytes:
        raise AssertionError("must not re-encode custom_voice when input_references is provided")

    monkeypatch.setattr(base64, "b64encode", _forbid_encode)

    # Positive control: valid pre-encoded input_references succeeds without re-encoding.
    ok_refs = [{"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64,QUJD", "format": "wav"}}]
    _, _, ok_body = build_openrouter_request(
        "sk-or-test", FISH_S3_PRO, req, custom_voice=valid_cv, input_references=ok_refs
    )
    assert json.loads(ok_body.decode("utf-8"))["input_references"] == ok_refs

    with pytest.raises(ProviderError) as exc_info:
        build_openrouter_request("sk-or-test", FISH_S3_PRO, req, custom_voice=valid_cv, input_references=bad_refs)
    assert exc_info.value.kind == "invalid_input"


def test_p0_make_openrouter_provider_pre_encodes_input_references_once(monkeypatch):
    # P0: make_openrouter_provider pre-encodes custom_voice input_references once per provider instance across scenes.
    real_b64encode = base64.b64encode
    encode_calls = 0

    def counting_b64encode(data: bytes) -> bytes:
        nonlocal encode_calls
        encode_calls += 1
        return real_b64encode(data)

    monkeypatch.setattr(base64, "b64encode", counting_b64encode)
    seen_payloads: list[dict[str, Any]] = []

    def fake_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        seen_payloads.append(json.loads(body.decode("utf-8")))
        return ("audio/pcm;rate=24000;channels=1", SYNTHETIC_PCM)

    provider = make_openrouter_provider(
        {"OPENROUTER_API_KEY": "sk-or-test"}, FISH_S3_PRO, post=fake_post, custom_voice=_custom_voice()
    )
    assert encode_calls == 1

    provider(ProviderRequest("Scene one.", None, None, "custom:alice", None))
    provider(ProviderRequest("Scene two.", None, None, "custom:alice", None))
    assert encode_calls == 1
    assert len(seen_payloads) == 2
    assert "voice" not in seen_payloads[0]
    assert "voice" not in seen_payloads[1]
    assert seen_payloads[0]["input_references"] == seen_payloads[1]["input_references"]


def test_p0_validate_openrouter_custom_voice_exact_boundaries_and_defense_in_depth(monkeypatch):
    # P0: OpenRouter OpenAPI reference caps: valid at 15,728,622 bytes + 10,000-char stripped transcript
    # (validated arithmetically without base64 allocation); rejects empty audio, 15,728,623..15,728,640 bytes
    # (20 MiB data URI cap), 15,728,641 bytes (15 MiB decoded cap), and 10,001-char stripped transcript.
    def _forbid_encode(_data: bytes) -> bytes:
        raise AssertionError("validate_openrouter_custom_voice must check data URI cap arithmetically")

    monkeypatch.setattr(base64, "b64encode", _forbid_encode)

    # Exact passing boundary: 15,728,622 decoded bytes -> 22 + 20,971,496 = 20,971,518 <= 20,971,520.
    max_passing = _custom_voice(wav_bytes=b"\x00" * 15_728_622, transcript="  " + ("a" * 10_000) + "  ")
    assert validate_openrouter_custom_voice(max_passing) is None

    # Failing boundaries (each equivalence class + exact boundary):
    cases = [
        ("empty-audio", _custom_voice(wav_bytes=b""), "empty"),
        ("over-20mib-uri-by-1", _custom_voice(wav_bytes=b"\x00" * 15_728_623), "20 MiB"),
        ("exact-15mib-exceeds-20mib-uri", _custom_voice(wav_bytes=b"\x00" * (15 * 1024 * 1024)), "20 MiB"),
        ("over-15mib-decoded", _custom_voice(wav_bytes=b"\x00" * (15 * 1024 * 1024 + 1)), "15 MiB"),
        ("over-10000-char-transcript", _custom_voice(transcript="a" * 10_001), "10000"),
    ]
    for label, cv, expected_fragment in cases:
        violation = validate_openrouter_custom_voice(cv)
        assert violation is not None, f"expected violation for {label}"
        assert expected_fragment.lower() in violation.message.lower(), f"{label}: {violation.message}"

        with pytest.raises(ProviderError) as build_exc:
            build_openrouter_request(
                "sk-or-test", FISH_S3_PRO, ProviderRequest("Hi.", None, None, "custom:alice", None), custom_voice=cv
            )
        assert build_exc.value.kind == "invalid_input", label

        with pytest.raises(ProviderError) as make_exc:
            make_openrouter_provider({"OPENROUTER_API_KEY": "sk-or-test"}, FISH_S3_PRO, custom_voice=cv)
        assert make_exc.value.kind == "invalid_input", label


def test_p0_openrouter_cloning_timestamp_retry_preserves_input_references_and_redacts_key():
    # P0: 400/404/422 retry with want_timestamps=True preserves input_references and omits voice on retry;
    # 500 never retries (double-charge guard) and redacts OPENROUTER_API_KEY.
    seen_payloads: list[dict[str, Any]] = []

    def retry_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        payload = json.loads(body.decode("utf-8"))
        seen_payloads.append(payload)
        if "timestamp_granularities" in payload:
            raise ProviderError("HTTP 422 unsupported timestamp_granularities", status=422)
        return ("audio/pcm;rate=24000;channels=1", SYNTHETIC_PCM)

    cv = _custom_voice()
    provider = make_openrouter_provider(
        {"OPENROUTER_API_KEY": "sk-or-test"}, FISH_S3_PRO, post=retry_post, custom_voice=cv
    )
    a1 = provider(ProviderRequest("Scene one.", None, None, "custom:alice", None, want_timestamps=True))
    a2 = provider(ProviderRequest("Scene two.", None, None, "custom:alice", None, want_timestamps=True))
    assert a1.alignment is None and a2.alignment is None
    assert len(seen_payloads) == 3
    assert seen_payloads[0]["timestamp_granularities"] == ["word"]
    assert "timestamp_granularities" not in seen_payloads[1]
    assert "timestamp_granularities" not in seen_payloads[2]
    for p in seen_payloads:
        assert "voice" not in p
        assert p["input_references"] == seen_payloads[0]["input_references"]

    # Double-charge guard + key redaction on 500.
    secret = "sk-or-clone-secret-123"
    calls = 0

    def fail_500_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        nonlocal calls
        calls += 1
        raise ProviderError(f"HTTP 500 upstream leaked {secret}", status=500)

    provider2 = make_openrouter_provider(
        {"OPENROUTER_API_KEY": secret}, FISH_S3_PRO, post=fail_500_post, custom_voice=cv
    )
    with pytest.raises(ProviderError) as exc_info:
        provider2(ProviderRequest("Scene one.", None, None, "custom:alice", None, want_timestamps=True))
    assert calls == 1
    assert secret not in str(exc_info.value)


def _add_test_voice(
    tmp_path: Path,
    slug: str,
    *,
    transcript: str | None = "  Hello reference.  ",
) -> tuple[Path, bytes]:
    import wave

    from scenevoice.voices import add_voice, voice_wav_path

    voices_root = tmp_path / "voices"
    src_wav = tmp_path / f"{slug}_src.wav"
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x10" * 48000)
    src_wav.write_bytes(buf.getvalue())
    env = {"SCENEVOICE_VOICES_DIR": str(voices_root)}
    add_voice(slug, src_wav, transcript=transcript, env=env)
    return voices_root, voice_wav_path(slug, env=env).read_bytes()


def test_p0_run_synth_openrouter_cloning_provenance_and_regen_drift(tmp_path):
    # P0: run_synth with fish-audio/s3-pro (cloning-only) and custom OpenRouter author/slug (dual-mode)
    # records voice_ref_sha256, stripped voice_ref_text (or None), and optional WordAlignment in synth_record.json,
    # rejects non-custom voice on fish-audio/s3-pro offline, and fails closed on --scene N regen drift in either field.
    import hashlib

    from scenevoice.voices import voice_wav_path

    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "scenes": [
                    {"ordinal": 1, "title": "One", "body": "Hello from SceneVoice live probe."},
                    {"ordinal": 2, "title": "Two", "body": "Second scene."},
                ]
            }
        ),
        encoding="utf-8",
    )
    voices_root, ref_wav = _add_test_voice(tmp_path, "alice", transcript="  Hello reference.  ")
    ref_sha = hashlib.sha256(ref_wav).hexdigest()
    env = {"OPENROUTER_API_KEY": "sk-or-offline", "SCENEVOICE_VOICES_DIR": str(voices_root)}

    # 1. fish-audio/s3-pro rejects non-custom voice offline before factory or disk writes.
    called = False

    def forbid_factory(factory_env, m, **kwargs):
        nonlocal called
        called = True
        return make_openrouter_provider(factory_env, m, **kwargs)

    bad_out = tmp_path / "out_bad"
    err_bad = io.StringIO()
    code_bad = run_synth(
        plan, None, env, tmp_path / "missing.env", bad_out, "Leda", FISH_S3_PRO, None, forbid_factory, err_bad
    )
    assert code_bad == 1
    assert not called
    assert not bad_out.exists()
    assert "custom:<slug>" in err_bad.getvalue()

    # 2. fish-audio/s3-pro with custom:alice succeeds, sends input_references without voice,
    # and records voice_ref_sha256, stripped voice_ref_text, and WordAlignment.
    seen_payloads: list[dict[str, Any]] = []
    long_pcm = b"\x00\x00" * (44100 * 5 // 2)
    words_doc = dict(OBSERVED_WORDS_FIXTURE["response"])
    words_doc["audio"] = base64.b64encode(long_pcm).decode("ascii")
    words_bytes = json.dumps(words_doc).encode("utf-8")

    def fake_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        seen_payloads.append(json.loads(body.decode("utf-8")))
        return ("application/json", words_bytes)

    def factory(factory_env, m, **kwargs):
        return make_openrouter_provider(factory_env, m, post=fake_post, **kwargs)

    out_dir = tmp_path / "out_fish"
    err = io.StringIO()
    code = run_synth(
        plan, None, env, tmp_path / "missing.env", out_dir, "custom:alice", FISH_S3_PRO, None, factory, err
    )
    assert code == 0, err.getvalue()
    assert len(seen_payloads) == 2
    assert "voice" not in seen_payloads[0]
    assert seen_payloads[0]["input_references"][1] == {"type": "text", "text": "Hello reference."}

    record = json.loads((out_dir / "synth_record.json").read_text(encoding="utf-8"))
    assert len(record["scenes"]) == 2
    entry = record["scenes"][0]
    assert entry["voice"] == "custom:alice"
    assert entry["model"] == FISH_S3_PRO
    assert entry["voice_ref_sha256"] == ref_sha
    assert entry["voice_ref_text"] == "Hello reference."
    assert entry["alignment"] is not None and len(entry["alignment"]["words"]) == 5

    # 3. --scene 2 regen succeeds while voice reference and transcript are unchanged.
    err_regen_ok = io.StringIO()
    code_regen_ok = run_synth(
        plan,
        None,
        env,
        tmp_path / "missing.env",
        out_dir,
        "custom:alice",
        FISH_S3_PRO,
        None,
        factory,
        err_regen_ok,
        scene=2,
    )
    assert code_regen_ok == 0, err_regen_ok.getvalue()

    # 4. --scene 2 regen fails closed on voice_ref_text drift.
    meta_path = voices_root / "alice" / "voice.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    original_meta = json.dumps(meta)
    meta["transcript"] = "Changed transcript."
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    err_text_drift = io.StringIO()
    code_text_drift = run_synth(
        plan,
        None,
        env,
        tmp_path / "missing.env",
        out_dir,
        "custom:alice",
        FISH_S3_PRO,
        None,
        forbid_factory,
        err_text_drift,
        scene=2,
    )
    assert code_text_drift == 1
    assert not called
    assert "voice_ref_text" in err_text_drift.getvalue() or "transcript" in err_text_drift.getvalue().lower()
    meta_path.write_text(original_meta, encoding="utf-8")

    # 5. --scene 2 regen fails closed on voice_ref_sha256 drift.
    wav_path = voice_wav_path("alice", env=env)
    wav_path.write_bytes(ref_wav + b"\x00\x00")
    err_sha_drift = io.StringIO()
    code_sha_drift = run_synth(
        plan,
        None,
        env,
        tmp_path / "missing.env",
        out_dir,
        "custom:alice",
        FISH_S3_PRO,
        None,
        forbid_factory,
        err_sha_drift,
        scene=2,
    )
    assert code_sha_drift == 1
    assert not called
    assert "voice" in err_sha_drift.getvalue().lower() or "sha" in err_sha_drift.getvalue().lower()

    # 6. Custom OpenRouter author/slug with custom:bob (whitespace-only transcript) records voice_ref_text=None.
    _, bob_wav = _add_test_voice(tmp_path, "bob", transcript="   \t  ")
    bob_sha = hashlib.sha256(bob_wav).hexdigest()
    out_custom = tmp_path / "out_custom"
    err_custom = io.StringIO()
    code_custom = run_synth(
        plan, None, env, tmp_path / "missing.env", out_custom, "custom:bob", CUSTOM_MODEL, None, factory, err_custom
    )
    assert code_custom == 0, err_custom.getvalue()
    custom_record = json.loads((out_custom / "synth_record.json").read_text(encoding="utf-8"))
    assert custom_record["scenes"][0]["model"] == CUSTOM_MODEL
    assert custom_record["scenes"][0]["voice_ref_sha256"] == bob_sha
    assert custom_record["scenes"][0]["voice_ref_text"] is None


@pytest.mark.parametrize(
    ("case", "expected_fragment"),
    [
        pytest.param("oversized-wav", "20 MiB", id="oversized-reference-wav"),
        pytest.param("long-transcript", "10000", id="over-10000-char-transcript"),
    ],
)
def test_p0_run_synth_openrouter_validate_custom_voice_fails_fast_before_side_effects(
    tmp_path, case, expected_fragment
):
    # P0: run_synth runs spec.validate_custom_voice right after resolve_custom_voice — BEFORE creating
    # out_dir/audio, writing synth_record.json, or resolving OPENROUTER_API_KEY / key file.
    from scenevoice.voices import voice_wav_path

    voices_root, _ = _add_test_voice(
        tmp_path,
        "alice",
        transcript=("a" * 10_001) if case == "long-transcript" else "Short ok.",
    )
    env = {"SCENEVOICE_VOICES_DIR": str(voices_root)}  # no OPENROUTER_API_KEY
    if case == "oversized-wav":
        voice_wav_path("alice", env=env).write_bytes(b"\x00" * 15_728_623)

    broken_keys = tmp_path / "keys.env"
    broken_keys.write_bytes(b"\x00\xffbroken")
    out_dir = tmp_path / "out"
    called = False

    def forbid_factory(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("provider_factory must not be called")

    err = io.StringIO()
    code = run_synth(
        tmp_path / "missing-plan.json",
        None,
        env,
        tmp_path / "missing.env",
        out_dir,
        "custom:alice",
        FISH_S3_PRO,
        None,
        forbid_factory,
        err,
        key_file_path=broken_keys,
        progress_mode="json",
    )
    assert code == 1
    assert not called
    assert not out_dir.exists()
    event = json.loads(err.getvalue().strip())
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"
    assert expected_fragment.lower() in event["message"].lower()
