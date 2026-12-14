"""Deepgram TTS provider, registry, limits, hardened transport, and offline synth tests (P0/P1 + security)."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from scenevoice.synth import (
    PROVIDERS,
    PlanScene,
    ProviderError,
    ProviderRequest,
    check_body_chars,
    pcm_to_wav,
    provider_for_model,
    run_synth,
    validate_audio,
)
from scenevoice.synth.hosted_post import _NoRedirectHandler
from scenevoice.synth.limits import CHAR_LIMITS
from scenevoice.synth.make_deepgram_provider import (
    DEEPGRAM_ENDPOINTS,
    DEEPGRAM_MAX_RESPONSE_BYTES,
    _deepgram_post_with,
    build_deepgram_request,
    check_deepgram_voice,
    make_deepgram_provider,
    parse_deepgram_response,
)

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "deepgram"
SYNTHETIC_PCM = (FIXTURES_DIR / "tts_synthetic_24k_mono.pcm").read_bytes()
FLUX_OBSERVED = json.loads(
    (FIXTURES_DIR / "flux_v2_observed_2026-12-11.json").read_text(encoding="utf-8")
)
AURA2_SYNTHETIC = json.loads(
    (FIXTURES_DIR / "aura2_v1_synthetic.json").read_text(encoding="utf-8")
)

AURA_2 = "deepgram-aura-2"
FLUX = "deepgram-flux"


# --- Registry, voice validation & body limits (P0/P1) ---


def test_p0_deepgram_spec_and_registry_order():
    # P0: DEEPGRAM is registered second in PROVIDERS with both models, validate_voice, no instruction, and DEEPGRAM_API_KEY.
    assert [spec.id for spec in PROVIDERS] == [
        "openrouter",
        "deepgram",
        "elevenlabs",
        "local",
        "local_http",
    ]
    spec = provider_for_model(AURA_2)
    assert spec is not None
    assert provider_for_model(FLUX) is spec
    assert spec.id == "deepgram"
    assert spec.display_name == "Deepgram"
    assert spec.models == (AURA_2, FLUX)
    assert spec.voices is None
    assert spec.validate_voice is check_deepgram_voice
    assert spec.accepts_instruction is False
    assert spec.unsupported_label == "a Deepgram model"
    assert spec.local_alignment is False
    assert spec.env_names == ("DEEPGRAM_API_KEY",)
    assert spec.secret_env_name == "DEEPGRAM_API_KEY"
    assert spec.factory is make_deepgram_provider


def test_p0_deepgram_char_limits_enforced_at_2000_boundary():
    # P0: both Deepgram models enforce a 2,000-character body cap (boundary 2000 ok, 2001 refused).
    assert CHAR_LIMITS.get(AURA_2) == 2000
    assert CHAR_LIMITS.get(FLUX) == 2000
    for model in (AURA_2, FLUX):
        assert check_body_chars([PlanScene(1, "T", "a" * 2000)], model) is None
        bad = check_body_chars([PlanScene(1, "T", "a" * 2001)], model)
        assert bad is not None and bad.rule == "synth-limit" and "2000" in bad.message


@pytest.mark.parametrize(
    ("model", "voice", "valid"),
    [
        # Valid family-prefixed slugs (including '.', '_', '-')
        (AURA_2, "aura-2-thalia-en", True),
        (AURA_2, "aura-2-a1.b_c-d", True),
        (FLUX, "flux-haley-en", True),
        # Wrong-family prefix
        (AURA_2, "flux-haley-en", False),
        (FLUX, "aura-2-thalia-en", False),
        # Prefix with no slug or non-alnum start
        (AURA_2, "aura-2-", False),
        (AURA_2, "aura-2--bad", False),
        # Whitespace, trailing newline (fullmatch catches \n), control chars, URL metacharacters
        (AURA_2, "aura-2-thalia-en\n", False),
        (AURA_2, "aura-2-thalia en", False),
        (FLUX, "flux-haley&container=wav", False),
        (FLUX, "flux-haley?x=1", False),
        (FLUX, "flux-haley#frag", False),
        (FLUX, "flux-haley/path", False),
    ],
)
def test_p0_check_deepgram_voice_family_prefix_and_fullmatch(model, voice, valid):
    # P0: check_deepgram_voice enforces exact model-family prefix and safe slug characters via re.fullmatch.
    violation = check_deepgram_voice(model, voice)
    if valid:
        assert violation is None
    else:
        assert violation is not None
        assert violation.rule == "synth-option"
        assert violation.message.startswith("voice ")


# --- Request building & response parsing (P0) ---


def _req(body: str, voice: str) -> ProviderRequest:
    return ProviderRequest(
        body=body, previous_text=None, next_text=None, voice=voice, instruction=None
    )


@pytest.mark.parametrize(
    ("model", "voice", "expected_path"),
    [
        (AURA_2, "aura-2-thalia-en", "/v1/speak"),
        (FLUX, "flux-haley-en", "/v2/speak"),
    ],
)
def test_p0_build_deepgram_request_routes_endpoint_query_headers_and_json(
    model, voice, expected_path
):
    # P0: build_deepgram_request maps Aura-2 -> /v1/speak and Flux -> /v2/speak with Token auth, container=none, 24 kHz linear16.
    url, headers, body = build_deepgram_request(
        "dg-test-key", model, _req("Hello scene.", voice)
    )
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "api.deepgram.com", expected_path)
    assert parse_qs(parts.query) == {
        "model": [voice],
        "encoding": ["linear16"],
        "container": ["none"],
        "sample_rate": ["24000"],
    }
    assert headers == {
        "Authorization": "Token dg-test-key",
        "Content-Type": "application/json",
    }
    assert json.loads(body.decode("utf-8")) == {"text": "Hello scene."}
    assert DEEPGRAM_ENDPOINTS[model] == f"https://api.deepgram.com{expected_path}"


def test_p0_build_deepgram_request_rejects_unknown_model_without_fallback():
    # P0: unknown Deepgram model raises rather than silently falling back to /v1/speak.
    with pytest.raises((ProviderError, ValueError)):
        build_deepgram_request(
            "dg-test-key", "deepgram-unknown", _req("Hi", "aura-2-thalia-en")
        )


@pytest.mark.parametrize(
    "content_type",
    [
        FLUX_OBSERVED["response"]["headers"]["content-type"],
        AURA2_SYNTHETIC["aura2_response"]["content_type"],
        "AUDIO/L16; rate=24000; channels=1",
        "audio/pcm",
        'audio/pcm; rate="24000"; channels="1"',
    ],
)
def test_p0_parse_deepgram_response_accepts_valid_pcm_and_wraps_to_24k_mono_wav(content_type):
    # P0: valid audio/l16 or audio/pcm 24 kHz mono responses wrap bit-exactly via pcm_to_wav and pass validate_audio.
    audio = parse_deepgram_response(content_type, SYNTHETIC_PCM)
    assert audio.mime_type == "audio/wav"
    assert audio.wav == pcm_to_wav(SYNTHETIC_PCM, sample_rate=24000)
    assert validate_audio(audio) is None


@pytest.mark.parametrize(
    ("content_type", "body"),
    [
        pytest.param(
            "application/json",
            AURA2_SYNTHETIC["errors"]["200_json"].encode("utf-8"),
            id="json-200",
        ),
        pytest.param("text/html", b"<html>err</html>", id="html-200"),
        pytest.param("", SYNTHETIC_PCM, id="empty-ct"),
        pytest.param(None, SYNTHETIC_PCM, id="none-ct"),
        pytest.param("audio/l16;rate=16000", SYNTHETIC_PCM, id="wrong-rate"),
        pytest.param("audio/l16;rate=abc", SYNTHETIC_PCM, id="non-int-rate"),
        pytest.param("audio/l16;rate=24000;channels=2", SYNTHETIC_PCM, id="wrong-channels"),
        pytest.param("audio/l16;rate=24000;channels=stereo", SYNTHETIC_PCM, id="non-int-channels"),
        pytest.param("audio/l16;rate=24000", b"", id="empty-body"),
        pytest.param("audio/l16;rate=24000", b"\x00\x01\x02", id="odd-pcm"),
    ],
)
def test_p0_parse_deepgram_response_rejects_non_pcm_bad_params_empty_and_odd(content_type, body):
    # P0: non-PCM Content-Type, wrong rate/channels, empty body, or odd PCM length are rejected with kind='other'.
    with pytest.raises(ProviderError) as exc_info:
        parse_deepgram_response(content_type, body)
    assert exc_info.value.kind == "other"


# --- Hardened transport, failure_kind propagation, and security (P0 + key leak) ---


class _FakeResponse:
    def __init__(self, status: int, content_type: str | None, chunks: list[bytes]) -> None:
        self.status = status
        self.headers = {"Content-Type": content_type} if content_type is not None else {}
        self._chunks = list(chunks)
        self.unbounded_read_called = False

    def read(self, amt: int = -1) -> bytes:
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


def test_security_key_leak_deepgram_rejects_3xx_redirect_without_following():
    # Security (key leak): 3xx redirect is rejected without following so Authorization: Token is never forwarded.
    handler = _NoRedirectHandler()
    secret = "dg-redirect-secret-999"

    def redirect_opener(request: urllib.request.Request, timeout: float) -> Any:
        handler.redirect_request(request, io.BytesIO(), 302, "Found", {}, "https://evil.example/steal")

    with pytest.raises(ProviderError) as exc_info:
        _deepgram_post_with(
            "https://api.deepgram.com/v1/speak?model=aura-2-thalia-en",
            {"Authorization": f"Token {secret}"},
            b"{}",
            10.0,
            opener=redirect_opener,
        )
    assert exc_info.value.status == 302
    assert exc_info.value.kind == "other"
    assert secret not in str(exc_info.value)


def test_p0_deepgram_bounded_read_enforces_64_mib_cap():
    # P0: Deepgram transport enforces the 64 MiB bounded read cap and stops reading on overflow.
    assert DEEPGRAM_MAX_RESPONSE_BYTES == 64 * 1024 * 1024
    ok_resp = _FakeResponse(200, "audio/l16;rate=24000", [b"abcd", b"efgh"])
    ct, data = _deepgram_post_with(
        "https://api.deepgram.com/v1/speak",
        {},
        b"{}",
        10.0,
        opener=lambda req, timeout: ok_resp,
        max_bytes=8,
    )
    assert ct == "audio/l16;rate=24000" and data == b"abcdefgh"
    assert ok_resp.unbounded_read_called is False

    huge_resp = _FakeResponse(200, "audio/l16;rate=24000", [b"abcd", b"efgh", b"i", b"NEVER_READ"])
    with pytest.raises(ProviderError) as exc_info:
        _deepgram_post_with(
            "https://api.deepgram.com/v1/speak",
            {},
            b"{}",
            10.0,
            opener=lambda req, timeout: huge_resp,
            max_bytes=8,
        )
    assert huge_resp.unbounded_read_called is False
    assert b"NEVER_READ" in huge_resp._chunks
    assert exc_info.value.kind == "other"


def test_security_key_leak_deepgram_redacts_token_in_straddler_http_error_and_transport_error():
    # Security (key leak): raw and stripped DEEPGRAM_API_KEY never leak in straddling HTTP error excerpts or URLError/OSError.
    raw_key = "  dg-straddler-secret-0123456789  "
    stripped = raw_key.strip()
    err_body = ("x" * 490 + stripped + " tail").encode("utf-8")

    def http_opener(request: urllib.request.Request, timeout: float) -> Any:
        raise urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized", {}, io.BytesIO(err_body)
        )

    with pytest.raises(ProviderError) as exc_info:
        _deepgram_post_with(
            "https://api.deepgram.com/v1/speak",
            {"Authorization": f"Token {stripped}"},
            b"{}",
            10.0,
            opener=http_opener,
            extra_secrets=(raw_key,),
        )
    assert stripped not in str(exc_info.value)
    assert "[redacted]" in str(exc_info.value)
    assert exc_info.value.status == 401 and exc_info.value.kind == "bad_key"

    def url_opener(request: urllib.request.Request, timeout: float) -> Any:
        raise urllib.error.URLError("x" * 190 + stripped + " end")

    with pytest.raises(ProviderError) as url_exc:
        _deepgram_post_with(
            "https://api.deepgram.com/v1/speak",
            {"Authorization": f"Token {stripped}"},
            b"{}",
            10.0,
            opener=url_opener,
            extra_secrets=(raw_key,),
        )
    assert stripped not in str(url_exc.value)
    assert url_exc.value.transport is True and url_exc.value.kind == "provider_down"


@pytest.mark.parametrize(
    ("status", "expected_kind"),
    [
        (402, "quota"),
        (401, "bad_key"),
        (429, "quota"),
        (500, "provider_down"),
    ],
)
def test_p0_make_deepgram_provider_sets_deepgram_failure_kind_and_redacts_key(status, expected_kind):
    # P0 + security (key leak): provider closure attaches failure_kind("deepgram", ...) so 402 -> quota, and redacts raw key.
    raw_key = "  dg-closure-secret-555  "

    def failing_post(url: str, headers: dict[str, str], body: bytes, timeout: float):
        raise ProviderError(f"HTTP {status} echoed {raw_key.strip()}", status=status)

    provider = make_deepgram_provider({"DEEPGRAM_API_KEY": raw_key}, AURA_2, post=failing_post)
    with pytest.raises(ProviderError) as exc_info:
        provider(_req("Hello", "aura-2-thalia-en"))
    assert exc_info.value.status == status
    assert exc_info.value.kind == expected_kind
    assert raw_key.strip() not in str(exc_info.value)


# --- Offline end-to-end run_synth wiring (P0) ---


def test_p0_run_synth_deepgram_writes_valid_wav_and_six_field_record(tmp_path):
    # P0: run_synth with Deepgram writes 24 kHz mono WAV and 6-field synth_record.json with alignment=null.
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps({"scenes": [{"ordinal": 1, "title": "Intro", "body": "Hello Deepgram."}]}),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    seen: list[tuple[str, dict[str, str], bytes]] = []

    def fake_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        seen.append((url, headers, body))
        return "audio/l16;rate=24000", SYNTHETIC_PCM

    err = io.StringIO()
    code = run_synth(
        plan,
        None,
        {"DEEPGRAM_API_KEY": "dg-e2e-key"},
        tmp_path / ".env",
        out,
        "flux-haley-en",
        FLUX,
        None,
        lambda env, model: make_deepgram_provider(env, model, post=fake_post),
        err,
    )
    assert code == 0, err.getvalue()
    assert len(seen) == 1
    assert seen[0][0].startswith("https://api.deepgram.com/v2/speak?")
    wav_bytes = (out / "audio" / "001.wav").read_bytes()
    assert wav_bytes == pcm_to_wav(SYNTHETIC_PCM, sample_rate=24000)
    record = json.loads((out / "synth_record.json").read_text(encoding="utf-8"))
    assert list(record) == ["scenes"]
    assert len(record["scenes"]) == 1
    entry = record["scenes"][0]
    assert set(entry) == {"ordinal", "sha256", "voice", "model", "instruction", "alignment"}
    assert entry["model"] == FLUX
    assert entry["voice"] == "flux-haley-en"
    assert entry["instruction"] is None
    assert entry["alignment"] is None


@pytest.mark.parametrize(
    ("voice", "instruction", "body", "expected_snippet"),
    [
        pytest.param("flux-haley-en", None, "Hello.", "aura-2-", id="wrong-family-voice"),
        pytest.param("aura-2-thalia-en", "Warm tone", "Hello.", "not supported", id="instruction-refused"),
        pytest.param("aura-2-thalia-en", None, "a" * 2001, "2000", id="over-2000-chars"),
    ],
)
def test_p0_run_synth_deepgram_refuses_invalid_inputs_before_key_read_or_network(
    tmp_path, voice, instruction, body, expected_snippet
):
    # P0 + security (paid call without confirm / no premature key read): invalid voice, --instruction, or >2000 chars fail with invalid_input before key lookup or provider factory.
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps({"scenes": [{"ordinal": 1, "title": "Intro", "body": body}]}),
        encoding="utf-8",
    )
    unreadable_dotenv = tmp_path / "dotenv-dir"
    unreadable_dotenv.mkdir()  # reading .env would fail if reached
    called = []

    def never_called(env, model):
        called.append((env, model))
        raise AssertionError("provider_factory must not be called")

    err = io.StringIO()
    code = run_synth(
        plan,
        None,
        {},
        unreadable_dotenv,
        tmp_path / "out",
        voice,
        AURA_2,
        instruction,
        never_called,
        err,
        progress_mode="json",
    )
    assert code == 1
    assert not called
    event = json.loads(err.getvalue().strip().splitlines()[-1])
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"
    assert expected_snippet in event["message"]
