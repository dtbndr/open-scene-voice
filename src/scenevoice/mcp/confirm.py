"""Hybrid elicitation and single-use confirm_token paid-call confirmation gate."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import mcp.types as types
from mcp.shared.exceptions import MCPError, NoBackChannelError
from pydantic import BaseModel, Field

DEFAULT_TTL_SECONDS = 300.0
MAX_PENDING_TOKENS = 64

_ELICITATION_UNSUPPORTED_CODES: frozenset[int] = frozenset(
    {
        types.METHOD_NOT_FOUND,
        types.MISSING_REQUIRED_CLIENT_CAPABILITY,
    }
)
_FORM_ELICITATION_CAPABILITY = types.ClientCapabilities(
    elicitation=types.ElicitationCapability(form=types.FormElicitationCapability())
)


class ConfirmSchema(BaseModel):
    """Form elicitation payload for approving a paid provider call."""

    confirm: bool = Field(description="Set to true to approve this paid provider call.")


@dataclass(frozen=True)
class ConfirmOutcome:
    """Result of the paid-call confirmation gate."""

    status: Literal["approved", "aborted", "confirmation_required"]
    reason: str | None = None
    confirm_token: str | None = None
    summary: dict[str, Any] | None = None
    expires_in_seconds: int | None = None
    message: str | None = None


@dataclass(frozen=True)
class _PendingToken:
    tool_name: str
    args_digest: str
    input_files_sha256: str
    expires_at: float


def canonical_args_digest(args: Mapping[str, Any]) -> str:
    """Deterministic SHA-256 digest of canonicalized tool arguments."""
    payload = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ConfirmStore:
    """In-memory single-use confirm_token store with TTL and bounded oldest-eviction capacity."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_entries: int = MAX_PENDING_TOKENS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _PendingToken] = OrderedDict()

    def _prune_expired_locked(self, now: float) -> None:
        expired = [tok for tok, entry in self._entries.items() if now >= entry.expires_at]
        for tok in expired:
            del self._entries[tok]

    def issue(self, tool_name: str, args_digest: str, input_files_sha256: str) -> str:
        """Mint a new single-use confirmation token bound to tool, args digest, and input files SHA-256."""
        now = self._clock()
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._prune_expired_locked(now)
            while len(self._entries) >= self.max_entries:
                self._entries.popitem(last=False)
            self._entries[token] = _PendingToken(
                tool_name=tool_name,
                args_digest=args_digest,
                input_files_sha256=input_files_sha256,
                expires_at=now + self.ttl_seconds,
            )
        return token

    def consume(
        self,
        token: str,
        *,
        tool_name: str,
        args_digest: str,
        input_files_sha256: str,
    ) -> bool:
        """Atomically validate and consume a token once; returns False on unknown, expired, reused, or mismatched."""
        now = self._clock()
        with self._lock:
            entry = self._entries.pop(token, None)
        if entry is None:
            return False
        if now >= entry.expires_at:
            return False
        if not hmac.compare_digest(entry.tool_name, tool_name):
            return False
        if not hmac.compare_digest(entry.args_digest, args_digest):
            return False
        if not hmac.compare_digest(entry.input_files_sha256, input_files_sha256):
            return False
        return True


def _supports_form_elicitation(ctx: Any) -> bool:
    if ctx is None:
        return False
    session = getattr(ctx, "session", None)
    if session is None:
        return False
    check = getattr(session, "check_client_capability", None)
    if not callable(check):
        return False
    return bool(check(_FORM_ELICITATION_CAPABILITY))


async def confirm_hosted_call(
    *,
    ctx: Any,
    store: ConfirmStore,
    tool_name: str,
    args: Mapping[str, Any],
    input_files_sha256: str,
    message: str,
    summary: Mapping[str, Any],
    confirm_token: str | None = None,
) -> ConfirmOutcome:
    """Fail-closed paid-call gate: elicitation when supported, single-use confirm_token only when unsupported."""
    args_digest = canonical_args_digest(args)

    if confirm_token is not None:
        if store.consume(
            confirm_token,
            tool_name=tool_name,
            args_digest=args_digest,
            input_files_sha256=input_files_sha256,
        ):
            return ConfirmOutcome(status="approved")
        return ConfirmOutcome(
            status="aborted",
            reason="Invalid, expired, reused, or mismatched confirm_token.",
        )

    if _supports_form_elicitation(ctx):
        try:
            result = await ctx.elicit(message=message, schema=ConfirmSchema)
        except MCPError as exc:
            if isinstance(exc, NoBackChannelError) or exc.code in _ELICITATION_UNSUPPORTED_CODES:
                pass
            else:
                return ConfirmOutcome(status="aborted", reason="Paid call confirmation failed.")
        else:
            if result.action == "accept":
                data = getattr(result, "data", None)
                if data is not None and getattr(data, "confirm", False) is True:
                    return ConfirmOutcome(status="approved")
                return ConfirmOutcome(status="aborted", reason="Paid call declined by user.")
            return ConfirmOutcome(status="aborted", reason=f"Paid call {result.action}ed by user.")

    token = store.issue(
        tool_name=tool_name,
        args_digest=args_digest,
        input_files_sha256=input_files_sha256,
    )
    return ConfirmOutcome(
        status="confirmation_required",
        confirm_token=token,
        summary=dict(summary),
        expires_in_seconds=int(store.ttl_seconds),
        message=message,
    )
