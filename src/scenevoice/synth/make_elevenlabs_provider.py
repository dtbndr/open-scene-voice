"""ElevenLabs TTS provider factory.

Joins request building, the injected `post` and response parsing. Every failure
is a ProviderError, and the exact API key is redacted from every message raised.
The real network call is covered only by live acceptance.
"""

from collections.abc import Callable
from dataclasses import replace

from scenevoice.progress import failure_kind
from scenevoice.synth.build_elevenlabs_request import build_elevenlabs_request
from scenevoice.synth.elevenlabs_post import elevenlabs_post
from scenevoice.synth.parse_elevenlabs_response import parse_elevenlabs_response
from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.synth.redact_secret import redact_secret
from scenevoice.synth.resolved_custom_voice import (
    CUSTOM_VOICE_PREFIX,
    ResolvedCustomVoice,
)
from scenevoice.validation import Violation

_TIMEOUT_SECONDS = 180

Post = Callable[[str, dict[str, str], bytes, float], bytes]


def validate_elevenlabs_custom_voice(
    custom_voice: ResolvedCustomVoice,
) -> Violation | None:
    """Validate ElevenLabs custom voice link presence and ref_sha256 match offline."""
    link = custom_voice.elevenlabs
    if link is None:
        return Violation(
            "synth-option",
            f"custom voice {custom_voice.slug!r} is not linked to an ElevenLabs voice "
            f"(run `scenevoice voices upload {custom_voice.slug} --provider elevenlabs` to link it)",
        )
    if not link.voice_id.strip() or not link.voice_id.isprintable():
        return Violation(
            "synth-option",
            f"custom voice {custom_voice.slug!r} has an invalid ElevenLabs voice ID",
        )
    if link.ref_sha256 != custom_voice.sha256:
        return Violation(
            "synth-option",
            f"custom voice {custom_voice.slug!r} reference.wav has changed since ElevenLabs link "
            f"(ref_sha256 mismatch; run `scenevoice voices unlink {custom_voice.slug} --provider elevenlabs [--delete-remote]` "
            f"then `scenevoice voices upload {custom_voice.slug} --provider elevenlabs`)",
        )
    return None


def make_elevenlabs_provider(
    env: dict[str, str],
    model: str,
    post: Post = elevenlabs_post,
    *,
    custom_voice: ResolvedCustomVoice | None = None,
) -> Provider:
    raw_key = env["ELEVENLABS_API_KEY"]
    key = raw_key.strip()
    resolved_voice_id: str | None = None
    if custom_voice is not None:
        violation = validate_elevenlabs_custom_voice(custom_voice)
        if violation is not None:
            raise ProviderError(violation.message, kind="invalid_input")
        assert custom_voice.elevenlabs is not None
        resolved_voice_id = custom_voice.elevenlabs.voice_id

    def provider(request: ProviderRequest) -> ProviderAudio:
        try:
            if resolved_voice_id is not None:
                effective_request = replace(request, voice=resolved_voice_id)
            else:
                if request.voice.startswith(CUSTOM_VOICE_PREFIX):
                    raise ProviderError(
                        f"custom voice {request.voice!r} requires a linked ElevenLabs custom_voice",
                        kind="invalid_input",
                    )
                effective_request = request
            url, headers, payload = build_elevenlabs_request(key, model, effective_request)
            if post is elevenlabs_post:
                raw = elevenlabs_post(
                    url, headers, payload, _TIMEOUT_SECONDS, extra_secrets=(raw_key,)
                )
            else:
                raw = post(url, headers, payload, _TIMEOUT_SECONDS)
            return parse_elevenlabs_response(raw)
        except ProviderError as exc:
            kind = exc.kind or failure_kind("tts", exc.status, transport=exc.transport)
            raise ProviderError(
                redact_secret(str(exc), raw_key),
                status=exc.status,
                transport=exc.transport,
                kind=kind,
                error_code=exc.error_code,
            ) from exc
        except Exception as exc:
            message = f"ElevenLabs request failed: {type(exc).__name__}"
            raise ProviderError(
                redact_secret(message, raw_key),
                kind=failure_kind("tts", None, transport=False),
            ) from exc

    return provider
