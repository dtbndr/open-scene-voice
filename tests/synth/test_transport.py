"""Transport tests for hosted_post / hosted_request_with and ElevenLabs transport (no network)."""

import io
import json
import sys
import urllib.error
import urllib.request

import pytest

import scenevoice.synth.elevenlabs_post  # noqa: F401  (ensures the module is loaded)
from scenevoice.synth.hosted_post import (
    _NoRedirectHandler,
    hosted_request_with,
)
from scenevoice.synth.provider import ProviderError
from scenevoice.synth.redact_secret import redact_secret
from scenevoice.synth.secret_header_values import secret_header_values
from scenevoice.synth.urllib_post import _map_error, _post_with


class _Response(io.BytesIO):
    def __init__(self, data, status, headers=None):
        super().__init__(data)
        self.status = status
        self.headers = headers if headers is not None else {}


def _http_error(code, body=b""):
    return urllib.error.HTTPError(
        "https://example.test/x", code, "msg", {}, io.BytesIO(body)
    )


def _opener_returning(data, status):
    def opener(request, timeout):
        return _Response(data, status)

    return opener


def test_post_with_returns_body_for_expected_status():
    result = _post_with(
        "https://example.test/p",
        {},
        b"{}",
        1,
        label="ElevenLabs",
        expect_status=200,
        opener=_opener_returning(b"ok", 200),
    )
    assert result == b"ok"


def test_post_with_rejects_other_success_status():
    with pytest.raises(ProviderError) as info:
        _post_with(
            "https://example.test/p",
            {},
            b"{}",
            1,
            label="ElevenLabs",
            expect_status=200,
            opener=_opener_returning(b"x", 201),
        )
    assert str(info.value) == "HTTP 201"


def test_post_with_maps_url_error_with_label():
    def opener(request, timeout):
        raise urllib.error.URLError("no route")

    with pytest.raises(ProviderError) as info:
        _post_with(
            "https://example.test/p",
            {},
            b"",
            1,
            label="ElevenLabs",
            expect_status=200,
            opener=opener,
        )
    assert str(info.value) == "ElevenLabs request failed: URLError: no route"


def test_map_error_http_status_is_in_the_message():
    error = _map_error(_http_error(401, b'{"detail": "x"}'), label="ElevenLabs")
    assert str(error) == 'HTTP 401 {"detail": "x"}'


def test_p0_elevenlabs_post_delegates_to_hosted_post_with_label_and_kind(monkeypatch):
    # P0: elevenlabs_post uses hardened hosted_post_with with label="ElevenLabs" and provider_kind="tts".
    elevenlabs_post_mod = sys.modules["scenevoice.synth.elevenlabs_post"]
    calls = []

    def fake_hosted_post(url, headers, body, timeout, **kwargs):
        calls.append((url, headers, body, timeout, kwargs))
        return ("application/json", b"raw")

    monkeypatch.setattr(elevenlabs_post_mod, "hosted_post_with", fake_hosted_post, raising=False)
    result = elevenlabs_post_mod.elevenlabs_post(
        "https://api.elevenlabs.io/v1/test",
        {"xi-api-key": "k"},
        b"{}",
        180,
        extra_secrets=(" k \n",),
    )
    assert calls, "positive control: hosted_post_with was called"
    assert result == b"raw"
    url, headers, body, timeout, kwargs = calls[0]
    assert (url, headers, body, timeout) == (
        "https://api.elevenlabs.io/v1/test",
        {"xi-api-key": "k"},
        b"{}",
        180,
    )
    assert kwargs["label"] == "ElevenLabs"
    assert kwargs["provider_kind"] == "tts"
    assert kwargs["extra_secrets"] == (" k \n",)


def test_security_key_leak_elevenlabs_post_rejects_redirect_caps_size_and_redacts():
    # Security (key leak) + P0: elevenlabs_post rejects 3xx redirects, enforces max_bytes cap, and redacts xi-api-key + extra_secrets.
    elevenlabs_post_mod = sys.modules["scenevoice.synth.elevenlabs_post"]
    raw_key = " el-secret-xyz \n"
    key = raw_key.strip()

    def redirect_opener(req, timeout):
        _NoRedirectHandler().redirect_request(
            req, io.BytesIO(b""), 302, "Found", {}, "https://evil.test/"
        )

    with pytest.raises(ProviderError) as redir_exc:
        elevenlabs_post_mod._elevenlabs_post_with(
            "https://api.elevenlabs.io/v1/test",
            {"xi-api-key": key},
            b"{}",
            10.0,
            opener=redirect_opener,
        )
    assert redir_exc.value.status == 302
    assert "ElevenLabs" in str(redir_exc.value)
    assert "redirect" in str(redir_exc.value).lower()

    with pytest.raises(ProviderError) as cap_exc:
        elevenlabs_post_mod._elevenlabs_post_with(
            "https://api.elevenlabs.io/v1/test",
            {"xi-api-key": key},
            b"{}",
            10.0,
            opener=_opener_returning(b"x" * 100, 200),
            max_bytes=50,
        )
    assert "exceeded 50 byte limit" in str(cap_exc.value)

    def err_opener(req, timeout):
        raise _http_error(401, f"bad key {raw_key} and {key}".encode())

    with pytest.raises(ProviderError) as leak_exc:
        elevenlabs_post_mod._elevenlabs_post_with(
            "https://api.elevenlabs.io/v1/test",
            {"xi-api-key": key},
            b"{}",
            10.0,
            opener=err_opener,
            extra_secrets=(raw_key,),
        )
    assert leak_exc.value.status == 401
    assert leak_exc.value.kind == "bad_key"
    assert key not in str(leak_exc.value)
    assert "[redacted]" in str(leak_exc.value)


def test_p0_hosted_request_with_delete_sends_no_body_and_enforces_hardening():
    # P0 + Security (key leak): hosted_request_with supports DELETE with body=None, rejects 3xx, enforces cap, redacts secrets.
    seen = []

    def ok_opener(req: urllib.request.Request, timeout: float):
        seen.append((req.get_method(), req.data, req.full_url, timeout))
        return _Response(b'{"status":"ok"}', 200, {"Content-Type": "application/json"})

    ct, data = hosted_request_with(
        "https://api.elevenlabs.io/v1/voices/v1",
        {"xi-api-key": "el-key-del"},
        None,
        30.0,
        method="DELETE",
        label="ElevenLabs",
        provider_kind="tts",
        opener=ok_opener,
    )
    assert ct == "application/json"
    assert data == b'{"status":"ok"}'
    assert seen == [("DELETE", None, "https://api.elevenlabs.io/v1/voices/v1", 30.0)]

    def redir_opener(req, timeout):
        _NoRedirectHandler().redirect_request(
            req, io.BytesIO(b""), 307, "Temporary Redirect", {}, "https://evil.test/"
        )

    with pytest.raises(ProviderError) as redir_exc:
        hosted_request_with(
            "https://api.elevenlabs.io/v1/voices/v1",
            {"xi-api-key": "el-key-del"},
            None,
            30.0,
            method="DELETE",
            label="ElevenLabs",
            provider_kind="tts",
            opener=redir_opener,
        )
    assert redir_exc.value.status == 307

    with pytest.raises(ProviderError) as cap_exc:
        hosted_request_with(
            "https://api.elevenlabs.io/v1/voices/v1",
            {"xi-api-key": "el-key-del"},
            None,
            30.0,
            method="DELETE",
            label="ElevenLabs",
            provider_kind="tts",
            opener=_opener_returning(b"a" * 32, 200),
            max_bytes=16,
        )
    assert "exceeded 16 byte limit" in str(cap_exc.value)

    raw_secret = " el-key-del \n"

    def err_opener(req, timeout):
        raise _http_error(403, f"denied for {raw_secret} / el-key-del".encode())

    with pytest.raises(ProviderError) as err_exc:
        hosted_request_with(
            "https://api.elevenlabs.io/v1/voices/v1",
            {"xi-api-key": "el-key-del"},
            None,
            30.0,
            method="DELETE",
            label="ElevenLabs",
            provider_kind="tts",
            opener=err_opener,
            extra_secrets=(raw_secret,),
        )
    assert "el-key-del" not in str(err_exc.value)
    assert "[redacted]" in str(err_exc.value)


def test_p0_hosted_request_extracts_error_code_past_500_chars_and_redacts_before_parsing():
    # P0 + Security (key leak): C2 structured error_code extracted from detail.status past char 500 after secret redaction.
    secret = "sk-eleven-secret-999"
    padding = "p" * 620
    payload = json.dumps(
        {
            "detail": {
                "message": f"Key {secret} blocked. {padding}",
                "status": "can_not_use_instant_voice_cloning",
            }
        }
    ).encode("utf-8")

    def err_opener(req, timeout):
        raise _http_error(403, payload)

    with pytest.raises(ProviderError) as exc_info:
        hosted_request_with(
            "https://api.elevenlabs.io/v1/voices/add",
            {"xi-api-key": secret},
            b"x",
            10.0,
            method="POST",
            label="ElevenLabs",
            provider_kind="tts",
            opener=err_opener,
            extra_secrets=(secret,),
        )
    err = exc_info.value
    assert err.status == 403
    assert err.error_code == "can_not_use_instant_voice_cloning"
    assert secret not in str(err)
    assert "[redacted]" in str(err)
    assert len(str(err)) <= len("HTTP 403 ") + 500


@pytest.mark.parametrize(
    ("body_obj", "expected_code"),
    [
        ({"error": {"code": "rate_limit.exceeded-1", "message": "slow down"}}, "rate_limit.exceeded-1"),
        ({"detail": {"status": "INVALID UPPERCASE OR SPACES"}}, None),
        ({"detail": {"status": "a" * 101}}, None),
        ({"error": {"code": "sk-secret-value-in-code"}}, None),
    ],
)
def test_p0_hosted_request_error_code_regex_and_secret_rejection(body_obj, expected_code):
    # P0 + Security (key leak): error.code is extracted when matching ^[a-z0-9_.-]{1,100}$, and redacted secrets or invalid strings are rejected.
    secret = "sk-secret-value-in-code"
    raw = json.dumps(body_obj).encode("utf-8")

    def err_opener(req, timeout):
        raise _http_error(400, raw)

    with pytest.raises(ProviderError) as exc_info:
        hosted_request_with(
            "https://openrouter.ai/api/v1/audio/speech",
            {"Authorization": f"Bearer {secret}"},
            b"{}",
            10.0,
            method="POST",
            label="OpenRouter",
            provider_kind="openrouter",
            opener=err_opener,
        )
    assert exc_info.value.error_code == expected_code
    assert secret not in str(exc_info.value)


@pytest.mark.parametrize("name", ["xi-api-key", "x-GOOG-api-KEY"])
def test_secret_headers_yield_their_value_in_any_case(name):
    assert secret_header_values({name: "k", "Content-Type": "application/json"}) == ["k"]


@pytest.mark.parametrize("name", ["Authorization"])
def test_authorization_yields_full_value_and_bare_bearer_token(name):
    assert secret_header_values({name: "Bearer tok"}) == ["Bearer tok", "tok"]


def test_security_key_leak_authorization_yields_full_value_and_bare_token_prefix():
    # Security (key leak): Deepgram Authorization `Token <key>` yields both the full header and bare token for redaction.
    assert secret_header_values({"Authorization": "Token dg-secret-123"}) == [
        "Token dg-secret-123",
        "dg-secret-123",
    ]


SECRET = "sk-distinct-123\n"


def test_raw_and_stripped_forms_are_replaced():
    message = "bad key 'sk-distinct-123\n' and sk-distinct-123 again sk-distinct-123"
    out = redact_secret(message, SECRET)
    assert "sk-distinct-123" not in out
    assert out.count("[redacted]") == 3


def test_message_without_secret_is_unchanged():
    assert redact_secret("scene 1: nothing here", SECRET) == "scene 1: nothing here"


def test_raw_form_with_padding_is_replaced_whole():
    out = redact_secret("x  key \n y", "  key \n")
    assert out == "x[redacted] y"


def test_empty_whitespace_and_none_secret_leave_message_unchanged():
    message = "keep  \n this"
    for secret in ("", "  \n\t", None):
        assert redact_secret(message, secret) == message
