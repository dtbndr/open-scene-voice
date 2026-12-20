"""Offline fixture-backed tests for scenevoice.synth.elevenlabs_voices (P0/P1 + security)."""

from __future__ import annotations

import base64
import io
import json
import urllib.error
import wave
from pathlib import Path
from typing import Any

import pytest

from scenevoice.synth.elevenlabs_voices import (
    DEFAULT_DESIGN_MODEL_ID,
    ELEVENLABS_CREATE_DESIGNED_URL,
    ELEVENLABS_DESIGN_URL,
    ELEVENLABS_IVC_ADD_URL,
    ELEVENLABS_VOICES_URL,
    IVC_FREE_TIER_ERROR_CODE,
    create_elevenlabs_designed_voice,
    delete_elevenlabs_voice,
    design_elevenlabs_voice,
    upload_elevenlabs_ivc,
)
from scenevoice.synth.hosted_post import hosted_request_with
from scenevoice.synth.provider import ProviderError

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "elevenlabs"
RAW_KEY = " el-test-secret-key \n"
KEY = RAW_KEY.strip()
VALID_DESC = "A warm, calm baritone narrator with crisp studio diction."
VALID_TEXT = (
    "Good evening, everyone. Tonight we explore how careful pacing, natural breath, "
    "and clear articulation bring every story to life on screen."
)


def _fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _make_recorder(response_bytes: bytes, content_type: str = "application/json"):
    calls: list[dict[str, Any]] = []

    def fake_request(
        url: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout: float,
        *,
        method: str = "POST",
        label: str,
        provider_kind: str,
        extra_secrets: tuple[str, ...] = (),
    ) -> tuple[str, bytes]:
        calls.append(
            {
                "url": url,
                "headers": headers,
                "body": body,
                "timeout": timeout,
                "method": method,
                "label": label,
                "provider_kind": provider_kind,
                "extra_secrets": extra_secrets,
            }
        )
        return content_type, response_bytes

    return calls, fake_request


# --- design_elevenlabs_voice (P0) ---


@pytest.mark.parametrize(
    ("desc", "text"),
    [
        ("short desc 19 chars", None),
        ("x" * 1001, None),
        ("   " * 10, None),
        ("A warm narrator with\nnewline control char.", None),
        (VALID_DESC, "a" * 99),
        (VALID_DESC, "a" * 1001),
        (VALID_DESC, "   " * 40),
        (VALID_DESC, ("a" * 100) + "\x00"),
    ],
)
def test_p0_design_voice_offline_validation_rejects_invalid_inputs_without_transport(desc, text):
    # P0: design_elevenlabs_voice validates voice_description (20..1000 printable) and text (100..1000 printable) offline.
    calls, request_fn = _make_recorder(_fixture_bytes("design_voice_pcm_24000_2026-12-17.json"))
    with pytest.raises(ProviderError) as exc_info:
        design_elevenlabs_voice(RAW_KEY, desc, text=text, request_fn=request_fn)
    assert exc_info.value.kind == "invalid_input"
    assert calls == []


def test_p0_design_voice_auto_generate_text_payload_and_pcm_wav_normalization():
    # P0: text=None sends auto_generate_text=True (omitting text) to pcm_24000 endpoint, decodes audio_base_64, normalizes WAV, resolves transcript.
    calls, request_fn = _make_recorder(_fixture_bytes("design_voice_pcm_24000_2026-12-17.json"))
    result = design_elevenlabs_voice(RAW_KEY, VALID_DESC, request_fn=request_fn)

    assert len(calls) == 1
    call = calls[0]
    assert call["url"] == ELEVENLABS_DESIGN_URL
    assert call["method"] == "POST"
    assert call["headers"] == {"xi-api-key": KEY, "Content-Type": "application/json"}
    assert call["extra_secrets"] == (RAW_KEY,)
    payload = json.loads(call["body"].decode("utf-8"))
    assert payload == {
        "voice_description": VALID_DESC,
        "model_id": DEFAULT_DESIGN_MODEL_ID,
        "auto_generate_text": True,
    }
    assert "text" not in payload

    assert len(result.previews) == 2
    assert result.previews[0].generated_voice_id == "gen_voice_preview_001"
    assert result.previews[1].generated_voice_id == "gen_voice_preview_002"
    assert result.transcript.startswith("Good evening, everyone.")
    for preview in result.previews:
        assert preview.wav_bytes[:4] == b"RIFF"
        assert 1.5 <= preview.duration_s <= 30.0
        assert len(preview.sha256) == 64
        with wave.open(io.BytesIO(preview.wav_bytes), "rb") as reader:
            assert (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) == (24000, 1, 2)


def test_p0_design_voice_explicit_text_mutual_exclusion_and_transcript_fallback():
    # P0: explicit text sends text and omits auto_generate_text; falls back to sent text if response text is blank/absent.
    fixture_doc = json.loads(_fixture_bytes("design_voice_pcm_24000_2026-12-17.json"))
    fixture_doc["text"] = "   "
    calls, request_fn = _make_recorder(json.dumps(fixture_doc).encode("utf-8"))

    result = design_elevenlabs_voice(
        RAW_KEY,
        VALID_DESC,
        text=VALID_TEXT,
        model_id="eleven_ttv_v3",
        request_fn=request_fn,
    )
    assert len(calls) == 1
    payload = json.loads(calls[0]["body"].decode("utf-8"))
    assert payload == {
        "voice_description": VALID_DESC,
        "model_id": "eleven_ttv_v3",
        "text": VALID_TEXT,
    }
    assert "auto_generate_text" not in payload
    assert result.transcript == VALID_TEXT


def test_p0_design_voice_auto_generate_requires_non_blank_response_text():
    # P0: when text=None (auto_generate_text), missing or blank response text fails with ProviderError.
    fixture_doc = json.loads(_fixture_bytes("design_voice_pcm_24000_2026-12-17.json"))
    fixture_doc["text"] = "   "
    calls, request_fn = _make_recorder(json.dumps(fixture_doc).encode("utf-8"))

    with pytest.raises(ProviderError) as exc_info:
        design_elevenlabs_voice(RAW_KEY, VALID_DESC, request_fn=request_fn)
    assert calls, "positive control: transport was called"
    assert "text" in str(exc_info.value).lower()


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.update({"previews": []}),
        lambda d: d["previews"][0].update({"generated_voice_id": "bad\nid"}),
        lambda d: d["previews"][0].update({"audio_base_64": "not!valid!base64"}),
        lambda d: d["previews"][0].update({"audio_base_64": base64.b64encode(b"\x01\x02\x03").decode("ascii")}),
    ],
)
def test_p0_design_voice_rejects_malformed_preview_responses(mutator):
    # P0: empty previews, non-printable generated_voice_id, invalid strict base64, and odd-length PCM16 are rejected.
    fixture_doc = json.loads(_fixture_bytes("design_voice_pcm_24000_2026-12-17.json"))
    mutator(fixture_doc)
    calls, request_fn = _make_recorder(json.dumps(fixture_doc).encode("utf-8"))

    with pytest.raises(ProviderError):
        design_elevenlabs_voice(RAW_KEY, VALID_DESC, request_fn=request_fn)
    assert calls, "positive control: transport was called"


# --- create_elevenlabs_designed_voice (P0) ---


def test_p0_create_designed_voice_posts_payload_and_validates_voice_id():
    # P0: create_elevenlabs_designed_voice POSTs JSON to /v1/text-to-voice and returns validated voice_id.
    calls, request_fn = _make_recorder(_fixture_bytes("create_designed_voice_2026-12-17.json"))
    created = create_elevenlabs_designed_voice(
        RAW_KEY,
        voice_name="Warm Narrator",
        voice_description=VALID_DESC,
        generated_voice_id="gen_voice_preview_001",
        request_fn=request_fn,
    )
    assert created.voice_id == "el_designed_voice_001"
    assert len(calls) == 1
    assert calls[0]["url"] == ELEVENLABS_CREATE_DESIGNED_URL
    assert calls[0]["method"] == "POST"
    assert json.loads(calls[0]["body"].decode("utf-8")) == {
        "voice_name": "Warm Narrator",
        "voice_description": VALID_DESC,
        "generated_voice_id": "gen_voice_preview_001",
    }

    bad_calls, bad_request = _make_recorder(json.dumps({"voice_id": "bad\nvoice"}).encode("utf-8"))
    with pytest.raises(ProviderError):
        create_elevenlabs_designed_voice(
            RAW_KEY,
            voice_name="Warm Narrator",
            voice_description=VALID_DESC,
            generated_voice_id="gen_voice_preview_001",
            request_fn=bad_request,
        )
    assert bad_calls


@pytest.mark.parametrize("endpoint", ["design", "create"])
def test_p0_design_and_create_voice_free_tier_403_fixture_maps_to_invalid_input(endpoint):
    # P0: ElevenLabs Voice Design HTTP 403 feature_unavailable fixture maps to kind="invalid_input" (not "bad_key") with paid-plan guidance.
    body = _fixture_bytes("design_free_tier_error_403_2026-12-17.json")

    def stub_opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(body))

    def request_via_hosted(url, headers, payload, timeout, **kwargs):
        return hosted_request_with(url, headers, payload, timeout, opener=stub_opener, **kwargs)

    with pytest.raises(ProviderError) as exc_info:
        if endpoint == "design":
            design_elevenlabs_voice(RAW_KEY, VALID_DESC, request_fn=request_via_hosted)
        else:
            create_elevenlabs_designed_voice(
                RAW_KEY,
                voice_name="Warm Narrator",
                voice_description=VALID_DESC,
                generated_voice_id="gen_voice_preview_001",
                request_fn=request_via_hosted,
            )
    err = exc_info.value
    assert err.status == 403
    assert err.kind == "invalid_input"
    assert err.error_code == "feature_unavailable"
    assert "paid plan" in str(err).lower()
    assert KEY not in str(err)
    assert RAW_KEY not in str(err)


@pytest.mark.parametrize("endpoint", ["design", "create"])
def test_security_key_leak_design_403_message_fallback_and_non_free_tier_403_stays_bad_key(endpoint):
    # P0 / Security (key leak): 403 feature_not_available message fallback maps to kind="invalid_input" and redacts raw/stripped key;
    # positive control: unrelated 403 stays kind="bad_key".
    def fallback_request(*args, **kwargs):
        raise ProviderError(
            f"HTTP 403 feature_not_available for {RAW_KEY} / {KEY}",
            status=403,
            kind="bad_key",
        )

    def invoke(req_fn):
        if endpoint == "design":
            design_elevenlabs_voice(RAW_KEY, VALID_DESC, request_fn=req_fn)
        else:
            create_elevenlabs_designed_voice(
                RAW_KEY,
                voice_name="Warm Narrator",
                voice_description=VALID_DESC,
                generated_voice_id="gen_voice_preview_001",
                request_fn=req_fn,
            )

    with pytest.raises(ProviderError) as exc_info:
        invoke(fallback_request)
    err = exc_info.value
    assert err.status == 403
    assert err.kind == "invalid_input"
    assert err.error_code == "feature_not_available"
    assert "paid plan" in str(err).lower()
    assert KEY not in str(err)
    assert RAW_KEY not in str(err)

    def other_403_request(*args, **kwargs):
        raise ProviderError(
            "HTTP 403 invalid_api_key",
            status=403,
            kind="bad_key",
            error_code="invalid_api_key",
        )

    with pytest.raises(ProviderError) as bad_key_info:
        invoke(other_403_request)
    assert bad_key_info.value.status == 403
    assert bad_key_info.value.kind == "bad_key"


# --- upload_elevenlabs_ivc (P0 + C2) ---


@pytest.mark.parametrize(
    ("fixture_name", "expected_id", "expected_verify", "remove_noise", "description"),
    [
        ("ivc_add_voice_2026-12-17.json", "el_ivc_voice_001", False, False, None),
        ("ivc_add_voice_requires_verification_2026-12-17.json", "el_ivc_voice_002", True, True, "Studio reference"),
    ],
)
def test_p0_upload_ivc_multipart_payload_and_response_parsing(
    fixture_name, expected_id, expected_verify, remove_noise, description
):
    # P0: upload_elevenlabs_ivc sends stdlib multipart/form-data to /v1/voices/add and parses voice_id + requires_verification.
    calls, request_fn = _make_recorder(_fixture_bytes(fixture_name))
    wav_payload = b"RIFF\x24\x00\x00\x00WAVEfmt "

    uploaded = upload_elevenlabs_ivc(
        RAW_KEY,
        name="Studio Host",
        wav_bytes=wav_payload,
        description=description,
        remove_background_noise=remove_noise,
        request_fn=request_fn,
    )
    assert uploaded.voice_id == expected_id
    assert uploaded.requires_verification is expected_verify
    assert len(calls) == 1
    call = calls[0]
    assert call["url"] == ELEVENLABS_IVC_ADD_URL
    assert call["method"] == "POST"
    ct = call["headers"]["Content-Type"]
    assert ct.startswith("multipart/form-data; boundary=")
    body = call["body"]
    assert b'name="name"\r\n\r\nStudio Host' in body
    expected_noise = b"true" if remove_noise else b"false"
    assert b'name="remove_background_noise"\r\n\r\n' + expected_noise in body
    assert b'name="files"; filename="reference.wav"\r\nContent-Type: audio/wav\r\n\r\n' + wav_payload in body
    if description is not None:
        assert b'name="description"\r\n\r\nStudio reference' in body
    else:
        assert b'name="description"' not in body


def test_p0_upload_ivc_free_tier_403_past_500_chars_overrides_kind_to_invalid_input():
    # P0 (C2): Free-tier IVC refusal past char 500 in HTTP 403 body maps to kind="invalid_input" (not "bad_key") with Starter+ guidance.
    padding = "x" * 620
    body = json.dumps(
        {
            "detail": {
                "message": f"Upgrade required for {KEY}. {padding}",
                "status": IVC_FREE_TIER_ERROR_CODE,
            }
        }
    ).encode("utf-8")

    def stub_opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(body))

    def request_via_hosted(url, headers, payload, timeout, **kwargs):
        return hosted_request_with(url, headers, payload, timeout, opener=stub_opener, **kwargs)

    with pytest.raises(ProviderError) as exc_info:
        upload_elevenlabs_ivc(
            RAW_KEY,
            name="Studio Host",
            wav_bytes=b"RIFF\x24\x00\x00\x00WAVE",
            request_fn=request_via_hosted,
        )
    err = exc_info.value
    assert err.status == 403
    assert err.kind == "invalid_input"
    assert err.error_code == IVC_FREE_TIER_ERROR_CODE
    assert "Starter+" in str(err)
    assert KEY not in str(err)


@pytest.mark.parametrize("status", [400, 402, 422])
def test_p0_upload_ivc_free_tier_message_fallback_across_statuses(status):
    # P0 (C2): Free-tier IVC refusal via message fallback on 400/402/422 also maps to kind="invalid_input" and preserves status.
    def failing_request(*args, **kwargs):
        raise ProviderError(
            f"HTTP {status} {IVC_FREE_TIER_ERROR_CODE}",
            status=status,
            kind="other",
        )

    with pytest.raises(ProviderError) as exc_info:
        upload_elevenlabs_ivc(
            RAW_KEY,
            name="Studio Host",
            wav_bytes=b"RIFF\x24\x00\x00\x00WAVE",
            request_fn=failing_request,
        )
    assert exc_info.value.status == status
    assert exc_info.value.kind == "invalid_input"
    assert "Starter+" in str(exc_info.value)


# --- delete_elevenlabs_voice (P0) ---


def test_p0_delete_voice_url_quotes_id_and_sends_delete_without_body():
    # P0: delete_elevenlabs_voice sends DELETE /v1/voices/{quote(voice_id, safe='')} with body=None.
    calls, request_fn = _make_recorder(_fixture_bytes("delete_voice_2026-12-17.json"))
    delete_elevenlabs_voice(RAW_KEY, "voice/id?foo=1", request_fn=request_fn)

    assert len(calls) == 1
    assert calls[0]["method"] == "DELETE"
    assert calls[0]["body"] is None
    assert calls[0]["url"] == f"{ELEVENLABS_VOICES_URL}/voice%2Fid%3Ffoo%3D1"
    assert calls[0]["headers"] == {"xi-api-key": KEY}


# --- Key redaction across all 4 endpoints (Security: key leak) ---


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: ProviderError(f"leaked raw={RAW_KEY} stripped={KEY}", status=500),
        lambda: RuntimeError(f"unexpected {RAW_KEY} / {KEY}"),
    ],
)
def test_security_key_leak_all_endpoints_redact_raw_and_stripped_key(exc_factory):
    # Security (key leak): raw and stripped ELEVENLABS_API_KEY are redacted on ProviderError and unexpected exceptions across all 4 endpoints.
    def exploding_request(*args, **kwargs):
        raise exc_factory()

    invocations = [
        lambda: design_elevenlabs_voice(RAW_KEY, VALID_DESC, request_fn=exploding_request),
        lambda: create_elevenlabs_designed_voice(
            RAW_KEY,
            voice_name="Narrator",
            voice_description=VALID_DESC,
            generated_voice_id="gen_1",
            request_fn=exploding_request,
        ),
        lambda: upload_elevenlabs_ivc(
            RAW_KEY,
            name="Narrator",
            wav_bytes=b"RIFF\x24\x00\x00\x00WAVE",
            request_fn=exploding_request,
        ),
        lambda: delete_elevenlabs_voice(RAW_KEY, "voice_1", request_fn=exploding_request),
    ]
    for invoke in invocations:
        with pytest.raises(ProviderError) as exc_info:
            invoke()
        msg = str(exc_info.value)
        assert KEY not in msg
        assert RAW_KEY not in msg
