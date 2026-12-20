"""Structured `--progress {text,json}` stderr reporter for `scenevoice voices`."""

from __future__ import annotations

import sys

from scenevoice.progress import failure_kind, write_event
from scenevoice.synth.one_line import one_line
from scenevoice.synth.provider import ProviderError
from scenevoice.synth.redact_secret import redact_secret
from scenevoice.tools.local_http import LocalHttpError


class VoicesReporter:
    """Emit redacted `voices` stderr events in text (default) or JSON-lines mode."""

    def __init__(self, mode: str = "text") -> None:
        self.mode = mode

    @property
    def is_json(self) -> bool:
        return self.mode == "json"

    def fail(
        self,
        message: str,
        *,
        kind: str = "invalid_input",
        status: int | None = None,
        secret: str | None = None,
    ) -> int:
        redacted = redact_secret(message, secret)
        if self.is_json:
            write_event(
                sys.stderr,
                "voices",
                "fail",
                one_line(redacted),
                kind=kind,
                status=status,
            )
        else:
            print(f"scenevoice voices: FAIL {redacted}", file=sys.stderr)
        return 1

    def fail_provider_error(self, exc: ProviderError, *, secret: str | None = None) -> int:
        kind = exc.kind or failure_kind("tts", exc.status, transport=exc.transport)
        return self.fail(str(exc), kind=kind, status=exc.status, secret=secret)

    def fail_local_http_error(self, exc: LocalHttpError, message: str | None = None) -> int:
        is_down = exc.kind == "provider_down" or (
            exc.status is not None and 500 <= exc.status <= 599
        )
        kind = "provider_down" if is_down else "invalid_input"
        return self.fail(message if message is not None else exc.message, kind=kind, status=exc.status)

    def note(self, message: str, *, secret: str | None = None) -> None:
        redacted = redact_secret(message, secret)
        if self.is_json:
            write_event(sys.stderr, "voices", "note", one_line(redacted))
        else:
            print(f"scenevoice voices: NOTE {redacted}", file=sys.stderr)

    def ok(self, message: str, *, secret: str | None = None) -> None:
        redacted = redact_secret(message, secret)
        if self.is_json:
            write_event(sys.stderr, "voices", "ok", one_line(redacted))
        else:
            print(f"scenevoice voices: {redacted}", file=sys.stderr)
