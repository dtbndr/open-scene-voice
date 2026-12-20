"""Adapter-level tests for make_elevenlabs_provider with a fake `post` (no network)."""

import json

import paths_helper
import pytest

from scenevoice.synth import make_elevenlabs_provider
from scenevoice.synth.provider import ProviderAudio, ProviderError, ProviderRequest

FIXTURES = paths_helper.FIXTURES / "elevenlabs"
KEY = "dummy-eleven-key"
RAW_KEY = " dummy-eleven-key \n"
ENV = {"ELEVENLABS_API_KEY": RAW_KEY}
VOICE = "EXAVITQu4vr4xnSDxMaL"
URL = f"https://api.elevenlabs.io/v1/text-to-speech/{VOICE}/with-timestamps?output_format=pcm_24000"
MODELS = ["eleven_flash_v2_5", "eleven_v4"]


def fixture(name):
    return (FIXTURES / name).read_bytes()


class FakePost:
    def __init__(self, result=None, raises=None):
        self.result = fixture("success_flash.json") if result is None else result
        self.raises = raises
        self.calls = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, headers, body, timeout))
        if self.raises is not None:
            raise self.raises
        return self.result


def request():
    return ProviderRequest("It", None, "Next scene.", VOICE, None)


def call(post, model="eleven_flash_v2_5", env=ENV):
    return make_elevenlabs_provider(env, model, post=post)(request())


def error_of(post):
    with pytest.raises(ProviderError) as info:
        call(post)
    assert post.calls  # positive control: the fake was reached
    return info.value


def test_one_call_makes_one_post_with_stripped_key_and_timeout():
    post = FakePost()
    audio = call(post)
    assert isinstance(audio, ProviderAudio)
    assert audio.mime_type == "audio/wav"
    assert audio.alignment is not None
    assert len(post.calls) == 1
    url, headers, body, timeout = post.calls[0]
    assert url == URL
    assert headers == {"xi-api-key": KEY, "Content-Type": "application/json"}
    assert json.loads(body) == {
        "text": "It",
        "model_id": "eleven_flash_v2_5",
        "next_text": "Next scene.",
        "seed": 42,
    }
    assert timeout == 180


def test_construction_makes_no_post():
    post = FakePost()
    make_elevenlabs_provider(ENV, "eleven_flash_v2_5", post=post)
    assert post.calls == []


@pytest.mark.parametrize("model", MODELS[:1])
def test_model_in_body_is_the_factorys_model(model):
    post = FakePost()
    call(post, model=model)
    assert json.loads(post.calls[0][2])["model_id"] == model


def test_provider_error_is_redacted_and_chained():
    cause = ProviderError(f"HTTP 401 key {KEY} and {RAW_KEY}")
    error = error_of(FakePost(raises=cause))
    assert "[redacted]" in str(error)
    assert KEY not in str(error)
    assert error.__cause__ is cause


def test_other_exception_becomes_class_name_only():
    error = error_of(FakePost(raises=RuntimeError(KEY)))
    assert str(error) == "ElevenLabs request failed: RuntimeError"


def test_parse_failure_surfaces_its_text():
    error = error_of(FakePost(result=fixture("odd_pcm.json")))
    assert str(error) == "ElevenLabs response audio has an odd byte length"


@pytest.mark.parametrize("exc", [KeyboardInterrupt])
def test_base_exceptions_propagate(exc):
    post = FakePost(raises=exc())
    with pytest.raises(exc):
        call(post)
    assert post.calls


def test_provider_error_status_is_kept():
    error = error_of(FakePost(raises=ProviderError("HTTP 429", status=429)))
    assert error.status == 429
    assert error.transport is False


def test_provider_error_transport_is_kept():
    error = error_of(FakePost(raises=ProviderError("x", transport=True)))
    assert error.transport is True
    assert error.status is None


def test_security_key_leak_default_post_passes_raw_key_as_extra_secret(monkeypatch):
    # Security (key leak): default elevenlabs_post path passes extra_secrets=(raw_key,) to redact padded keys.
    import sys

    import scenevoice.synth.elevenlabs_post  # noqa: F401

    elevenlabs_post_mod = sys.modules["scenevoice.synth.elevenlabs_post"]
    seen_extra = []

    def fake_hosted_post(url, headers, body, timeout, **kwargs):
        seen_extra.append(kwargs.get("extra_secrets"))
        return ("application/json", fixture("success_flash.json"))

    monkeypatch.setattr(elevenlabs_post_mod, "hosted_post_with", fake_hosted_post, raising=False)
    audio = make_elevenlabs_provider(ENV, "eleven_flash_v2_5")(request())
    assert isinstance(audio, ProviderAudio)
    assert seen_extra == [(RAW_KEY,)]


def test_p0_provider_error_preserves_kind_and_maps_unexpected_exception_kind():
    # P0: make_elevenlabs_provider preserves explicit ProviderError.kind, derives fallback via failure_kind, and sets kind on unexpected exceptions.
    explicit = error_of(
        FakePost(raises=ProviderError("bad voice", status=403, kind="invalid_input", error_code="voice_not_found"))
    )
    assert explicit.kind == "invalid_input"
    assert explicit.status == 403
    assert explicit.error_code == "voice_not_found"

    derived = error_of(FakePost(raises=ProviderError("rate limited", status=429)))
    assert derived.kind == "quota"

    unexpected = error_of(FakePost(raises=RuntimeError(f"boom {KEY}")))
    assert unexpected.kind == "other"
    assert KEY not in str(unexpected)


def test_p0_make_elevenlabs_provider_eagerly_validates_custom_voice_and_substitutes_voice_id():
    # P0: make_elevenlabs_provider validates custom_voice eagerly at factory construction time (raising invalid_input on missing link
    # or ref_sha256 drift) and substitutes URL-quoted elevenlabs.voice_id via dataclasses.replace without altering build_elevenlabs_request.
    from scenevoice.synth.resolved_custom_voice import ResolvedCustomVoice
    from scenevoice.voices import ElevenLabsVoiceLink

    sha = "a" * 64
    post = FakePost()

    # Eager failure on missing link at construction time (before any provider call).
    unlinked = ResolvedCustomVoice("alice", b"wav", sha, None, elevenlabs=None)
    with pytest.raises(ProviderError) as exc_unlinked:
        make_elevenlabs_provider(ENV, "eleven_flash_v2_5", post=post, custom_voice=unlinked)
    assert exc_unlinked.value.kind == "invalid_input"
    assert post.calls == []

    # Eager failure on ref_sha256 drift at construction time.
    drifted = ResolvedCustomVoice("alice", b"wav", sha, None, elevenlabs=ElevenLabsVoiceLink("el_123", "b" * 64))
    with pytest.raises(ProviderError) as exc_drifted:
        make_elevenlabs_provider(ENV, "eleven_flash_v2_5", post=post, custom_voice=drifted)
    assert exc_drifted.value.kind == "invalid_input"
    assert post.calls == []

    # Linked & synced custom_voice substitutes URL-quoted voice_id into request URL.
    linked = ResolvedCustomVoice("alice", b"wav", sha, None, elevenlabs=ElevenLabsVoiceLink("el/id?x=1", sha))
    provider = make_elevenlabs_provider(ENV, "eleven_flash_v2_5", post=post, custom_voice=linked)
    audio = provider(ProviderRequest("It", None, None, "custom:alice", None))
    assert isinstance(audio, ProviderAudio)
    assert len(post.calls) == 1
    assert post.calls[0][0] == (
        "https://api.elevenlabs.io/v1/text-to-speech/el%2Fid%3Fx%3D1/with-timestamps?output_format=pcm_24000"
    )


def test_p0_make_elevenlabs_provider_defense_in_depth_rejects_unlinked_custom_voice_prefix():
    # P0: Defense-in-depth rejects custom:<slug> when custom_voice is None before calling post; preset voice ID still succeeds.
    post = FakePost()
    provider = make_elevenlabs_provider(ENV, "eleven_flash_v2_5", post=post)
    with pytest.raises(ProviderError) as exc_info:
        provider(ProviderRequest("It", None, None, "custom:alice", None))
    assert exc_info.value.kind == "invalid_input"
    assert post.calls == []

    # Positive control: preset voice ID calls post normally.
    audio = provider(request())
    assert isinstance(audio, ProviderAudio)
    assert len(post.calls) == 1
