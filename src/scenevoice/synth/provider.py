from collections.abc import Callable
from dataclasses import dataclass

from scenevoice.synth.alignment import SceneAlignment


@dataclass(frozen=True)
class ProviderAudio:
    """One provider response: declared MIME type and decoded WAV bytes."""

    mime_type: str
    wav: bytes
    alignment: SceneAlignment | None = None


class ProviderError(Exception):
    """Provider, JSON or base64 failure; carries its message.

    `status` is the HTTP status when there was one; `transport` is true when no
    HTTP response arrived (connection, timeout, protocol failure). `kind` names the
    failure kind when the provider knows it ("invalid_input": the sentence is plain
    and safe for the web to show); None lets the status decide. `error_code` carries
    a bounded structured provider error identifier when parsed from an HTTP error body.
    """

    def __init__(
        self,
        message: str = "",
        *,
        status: int | None = None,
        transport: bool = False,
        kind: str | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.transport = transport
        self.kind = kind
        self.error_code = error_code


@dataclass(frozen=True)
class ProviderRequest:
    """One scene's request: its body, the neighbouring bodies (None at the ends) and the settings."""

    body: str
    previous_text: str | None
    next_text: str | None
    voice: str
    instruction: str | None
    want_timestamps: bool = False


Provider = Callable[[ProviderRequest], ProviderAudio]
# (env, model) -> provider. A keyless (local) provider's factory is also given `directory=`, the project folder.
ProviderFactory = Callable[..., Provider]
