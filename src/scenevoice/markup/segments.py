"""Pause-segment compiler for SceneVoice portable markup."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .parse import MarkupNode


@dataclass(frozen=True)
class SpokenSegment:
    text: str


@dataclass(frozen=True)
class PauseSegment:
    ms: int


SynthSegment = SpokenSegment | PauseSegment


@dataclass(frozen=True)
class CompiledSegments:
    segments: tuple[SynthSegment, ...]
    unsupported_tags: tuple[str, ...]


def supports_native_pauses(model: str) -> bool:
    """Return True when the model compiles pause tags natively."""
    return False


def compile_segments(
    text_or_nodes: str | Sequence[MarkupNode],
    model: str,
) -> CompiledSegments:
    """Compile markup into ordered spoken and pause segments for synthesis."""
    return CompiledSegments(segments=(), unsupported_tags=())
