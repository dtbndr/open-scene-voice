"""Hybrid elicitation and confirm_token paid-call gate tests (P0 paid call without confirm)."""

from __future__ import annotations

import asyncio
from typing import Any

import mcp.types as types
import pytest
from mcp.server.elicitation import (
    AcceptedElicitation,
    CancelledElicitation,
    DeclinedElicitation,
)
from mcp.shared.exceptions import MCPError, NoBackChannelError

from scenevoice.mcp.confirm import (
    ConfirmSchema,
    ConfirmStore,
    canonical_args_digest,
    confirm_hosted_call,
)


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FakeSession:
    def __init__(self, *, supports_form: bool) -> None:
        self._supports_form = supports_form

    def check_client_capability(self, capability: types.ClientCapabilities) -> bool:
        return self._supports_form and capability.elicitation is not None


class _FakeContext:
    def __init__(
        self,
        *,
        supports_form: bool,
        elicit_result: Any = None,
        elicit_error: BaseException | None = None,
    ) -> None:
        self.session = _FakeSession(supports_form=supports_form)
        self._elicit_result = elicit_result
        self._elicit_error = elicit_error
        self.elicit_calls = 0

    async def elicit(self, message: str, schema: type[ConfirmSchema]) -> Any:
        self.elicit_calls += 1
        if self._elicit_error is not None:
            raise self._elicit_error
        return self._elicit_result


# ---------------------------------------------------------------------------
# P0: ConfirmStore single-use, TTL expiry, max-64 eviction, binding checks
# ---------------------------------------------------------------------------


def test_confirm_store_single_use_and_binding_validation() -> None:
    """P0 (paid call without confirm): token consumes once and rejects unknown, reused, arg-mismatched, or SHA-mismatched tokens."""
    clock = _FakeClock()
    store = ConfirmStore(ttl_seconds=300.0, max_entries=64, clock=clock)
    args_digest = canonical_args_digest({"script": "ep1.md", "provider": "google"})
    token = store.issue("synth", args_digest, "sha-aaa")

    assert store.consume("unknown-token", tool_name="synth", args_digest=args_digest, input_files_sha256="sha-aaa") is False
    assert store.consume(token, tool_name="synth", args_digest=args_digest, input_files_sha256="sha-aaa") is True
    # Single-use: second consume of same token must fail
    assert store.consume(token, tool_name="synth", args_digest=args_digest, input_files_sha256="sha-aaa") is False

    # Binding checks: tool_name, args_digest, and input_files_sha256 must all match
    t_tool = store.issue("synth", args_digest, "sha-aaa")
    assert store.consume(t_tool, tool_name="align", args_digest=args_digest, input_files_sha256="sha-aaa") is False

    t_args = store.issue("synth", args_digest, "sha-aaa")
    other_digest = canonical_args_digest({"script": "ep2.md", "provider": "google"})
    assert store.consume(t_args, tool_name="synth", args_digest=other_digest, input_files_sha256="sha-aaa") is False

    t_sha = store.issue("synth", args_digest, "sha-aaa")
    assert store.consume(t_sha, tool_name="synth", args_digest=args_digest, input_files_sha256="sha-bbb") is False


def test_confirm_store_ttl_expiry() -> None:
    """P0 (paid call without confirm): tokens expire after 5-minute TTL using injected monotonic clock."""
    clock = _FakeClock()
    store = ConfirmStore(ttl_seconds=300.0, clock=clock)
    digest = canonical_args_digest({"script": "ep1.md"})
    token = store.issue("synth", digest, "sha-1")
    token_before_expiry = store.issue("synth", digest, "sha-1")

    clock.advance(299.0)
    assert store.consume(token_before_expiry, tool_name="synth", args_digest=digest, input_files_sha256="sha-1") is True

    clock.advance(1.1)
    assert store.consume(token, tool_name="synth", args_digest=digest, input_files_sha256="sha-1") is False


def test_confirm_store_evicts_oldest_past_max_entries() -> None:
    """P0 (paid call without confirm): issuing past max_entries=64 evicts the oldest token."""
    clock = _FakeClock()
    store = ConfirmStore(ttl_seconds=300.0, max_entries=64, clock=clock)
    digest = canonical_args_digest({"script": "ep1.md"})

    tokens = [store.issue("synth", digest, f"sha-{i}") for i in range(65)]
    assert store.consume(tokens[0], tool_name="synth", args_digest=digest, input_files_sha256="sha-0") is False
    assert store.consume(tokens[1], tool_name="synth", args_digest=digest, input_files_sha256="sha-1") is True
    assert store.consume(tokens[64], tool_name="synth", args_digest=digest, input_files_sha256="sha-64") is True


# ---------------------------------------------------------------------------
# P0: confirm_hosted_call hybrid elicitation + confirm_token orchestrator
# ---------------------------------------------------------------------------


def test_confirm_hosted_call_elicitation_accept_approves() -> None:
    """P0 (paid call without confirm): elicitation accept with confirm=True approves execution."""
    store = ConfirmStore(clock=_FakeClock())
    ctx = _FakeContext(
        supports_form=True,
        elicit_result=AcceptedElicitation(data=ConfirmSchema(confirm=True)),
    )
    outcome = asyncio.run(
        confirm_hosted_call(
            ctx=ctx,
            store=store,
            tool_name="synth",
            args={"script": "ep1.md"},
            input_files_sha256="sha-1",
            message="Approve paid call?",
            summary={"provider": "google", "chars": 100},
        )
    )
    assert outcome.status == "approved"
    assert outcome.confirm_token is None
    assert ctx.elicit_calls == 1


@pytest.mark.parametrize(
    "elicit_result",
    [
        pytest.param(DeclinedElicitation(), id="p0-elicit-decline-no-fallback"),
        pytest.param(CancelledElicitation(), id="p0-elicit-cancel-no-fallback"),
        pytest.param(AcceptedElicitation(data=ConfirmSchema(confirm=False)), id="p0-elicit-confirm-false-no-fallback"),
    ],
)
def test_confirm_hosted_call_decline_cancel_or_false_aborts_without_token_fallback(
    elicit_result: Any,
) -> None:
    """P0 (paid call without confirm): decline, cancel, or confirm=False aborts and NEVER mints a confirm_token."""
    store = ConfirmStore(clock=_FakeClock())
    ctx = _FakeContext(supports_form=True, elicit_result=elicit_result)
    outcome = asyncio.run(
        confirm_hosted_call(
            ctx=ctx,
            store=store,
            tool_name="synth",
            args={"script": "ep1.md"},
            input_files_sha256="sha-1",
            message="Approve paid call?",
            summary={"provider": "google"},
        )
    )
    assert outcome.status == "aborted"
    assert outcome.confirm_token is None


def test_confirm_hosted_call_cancelled_error_propagates_without_token_fallback() -> None:
    """P0 (paid call without confirm): asyncio.CancelledError during elicitation aborts cleanly without minting a token."""
    store = ConfirmStore(clock=_FakeClock())
    ctx = _FakeContext(supports_form=True, elicit_error=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            confirm_hosted_call(
                ctx=ctx,
                store=store,
                tool_name="synth",
                args={"script": "ep1.md"},
                input_files_sha256="sha-1",
                message="Approve paid call?",
                summary={"provider": "google"},
            )
        )


@pytest.mark.parametrize(
    "ctx_factory",
    [
        pytest.param(lambda: _FakeContext(supports_form=False), id="p0-fallback-no-capability"),
        pytest.param(
            lambda: _FakeContext(
                supports_form=True,
                elicit_error=MCPError(types.METHOD_NOT_FOUND, "method not found"),
            ),
            id="p0-fallback-method-not-found",
        ),
        pytest.param(
            lambda: _FakeContext(
                supports_form=True,
                elicit_error=MCPError(types.MISSING_REQUIRED_CLIENT_CAPABILITY, "missing capability"),
            ),
            id="p0-fallback-missing-capability",
        ),
        pytest.param(
            lambda: _FakeContext(
                supports_form=True,
                elicit_error=NoBackChannelError("elicitation/create"),
            ),
            id="p0-fallback-no-back-channel",
        ),
    ],
)
def test_confirm_hosted_call_mints_bound_token_when_elicitation_unsupported(ctx_factory: Any) -> None:
    """P0 (paid call without confirm): unsupported elicitation mints a single-use bound confirm_token; retry consumes once and rejects tamper/replay."""
    clock = _FakeClock()
    store = ConfirmStore(ttl_seconds=300.0, clock=clock)
    ctx = ctx_factory()
    args = {"script": "ep1.md", "provider": "google"}
    summary = {"provider": "google", "chars": 42}

    first = asyncio.run(
        confirm_hosted_call(
            ctx=ctx,
            store=store,
            tool_name="synth",
            args=args,
            input_files_sha256="sha-orig",
            message="Approve paid call?",
            summary=summary,
        )
    )
    assert first.status == "confirmation_required"
    assert first.confirm_token is not None
    assert first.summary == summary
    assert first.expires_in_seconds == 300
    assert first.message == "Approve paid call?"

    # Tampered SHA-256 is rejected
    tampered = asyncio.run(
        confirm_hosted_call(
            ctx=ctx,
            store=store,
            tool_name="synth",
            args=args,
            input_files_sha256="sha-tampered",
            message="Approve paid call?",
            summary=summary,
            confirm_token=first.confirm_token,
        )
    )
    assert tampered.status == "aborted"

    # Re-issue a fresh token and verify valid retry approves once, then replay is rejected
    second = asyncio.run(
        confirm_hosted_call(
            ctx=ctx,
            store=store,
            tool_name="synth",
            args=args,
            input_files_sha256="sha-orig",
            message="Approve paid call?",
            summary=summary,
        )
    )
    assert second.status == "confirmation_required"
    assert second.confirm_token is not None

    approved = asyncio.run(
        confirm_hosted_call(
            ctx=ctx,
            store=store,
            tool_name="synth",
            args=args,
            input_files_sha256="sha-orig",
            message="Approve paid call?",
            summary=summary,
            confirm_token=second.confirm_token,
        )
    )
    assert approved.status == "approved"

    replayed = asyncio.run(
        confirm_hosted_call(
            ctx=ctx,
            store=store,
            tool_name="synth",
            args=args,
            input_files_sha256="sha-orig",
            message="Approve paid call?",
            summary=summary,
            confirm_token=second.confirm_token,
        )
    )
    assert replayed.status == "aborted"
