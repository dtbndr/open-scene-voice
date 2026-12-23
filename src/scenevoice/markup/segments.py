"""Pause-segment compiler for SceneVoice portable markup."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .compile import _MODEL_DIALECTS, _STRIP_ALL_DIALECT, compile_markup
from .parse import (
    InlineNode,
    MarkupError,
    MarkupNode,
    PauseNode,
    SpanNode,
    TextNode,
    parse_markup,
)
from .strip import (
    LiteralSegment,
    RemovedPointCue,
    RemovedSpanDelimiter,
    StripSegment,
    normalize_segments,
)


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


@dataclass(frozen=True)
class MarkupSummary:
    tags: tuple[str, ...]
    pause_requests: int


def summarize_markup(text_or_nodes: str | Sequence[MarkupNode]) -> MarkupSummary:
    """Summarize unique non-pause tags and pause-split spoken request count."""
    compiled = compile_segments(text_or_nodes, "")
    pause_requests = sum(
        1 for seg in compiled.segments if isinstance(seg, SpokenSegment) and seg.text.strip()
    )
    return MarkupSummary(tags=compiled.unsupported_tags, pause_requests=pause_requests)


def supports_native_pauses(model: str) -> bool:
    """Return True when the model compiles pause tags natively."""
    return _MODEL_DIALECTS.get(model, _STRIP_ALL_DIALECT).pause_mode != "strip"


def _has_pause_node(nodes: Sequence[MarkupNode]) -> bool:
    for node in nodes:
        if isinstance(node, PauseNode):
            return True
        if isinstance(node, SpanNode) and any(isinstance(child, PauseNode) for child in node.children):
            return True
    return False


def compile_segments(
    text_or_nodes: str | Sequence[MarkupNode],
    model: str,
) -> CompiledSegments:
    """Compile markup into ordered spoken and pause segments for synthesis.

    Models with native pause tags and non-native models with no pause tags
    delegate directly to compile_markup to preserve WS1 whitespace behavior.
    Non-native models with pause tags split spoken spans on PauseNode, drop
    empty gaps, coalesce adjacent pauses, and omit 'pause' from unsupported_tags.
    """
    nodes: Sequence[MarkupNode]
    if isinstance(text_or_nodes, str):
        parsed = parse_markup(text_or_nodes)
        if isinstance(parsed, MarkupError):
            raise ValueError(f"line {parsed.rel_line}: {parsed.message}")
        nodes = parsed
    else:
        nodes = text_or_nodes

    if supports_native_pauses(model) or not _has_pause_node(nodes):
        compiled = compile_markup(nodes, model)
        return CompiledSegments(
            segments=(SpokenSegment(compiled.text),),
            unsupported_tags=compiled.unsupported_tags,
        )

    dialect = _MODEL_DIALECTS.get(model, _STRIP_ALL_DIALECT)
    out: list[SynthSegment] = []
    buf: list[StripSegment] = []
    unsupported: list[str] = []
    seen_unsupported: set[str] = set()

    def record_unsupported(name: str) -> None:
        if name not in seen_unsupported:
            seen_unsupported.add(name)
            unsupported.append(name)

    def flush_spoken() -> None:
        if not buf:
            return
        rendered = normalize_segments(buf).strip()
        buf.clear()
        if rendered:
            out.append(SpokenSegment(rendered))

    def emit_pause(ms: int) -> None:
        flush_spoken()
        if out and isinstance(out[-1], PauseSegment):
            out[-1] = PauseSegment(out[-1].ms + ms)
        else:
            out.append(PauseSegment(ms))

    def process_inline(node: InlineNode) -> None:
        if isinstance(node, TextNode):
            buf.append(LiteralSegment(node.text))
        elif isinstance(node, PauseNode):
            emit_pause(node.ms)
        else:
            cue_token = dialect.cues.get(node.name)
            if cue_token is not None:
                buf.append(LiteralSegment(cue_token))
            else:
                buf.append(RemovedPointCue())
                record_unsupported(node.name)

    for node in nodes:
        if isinstance(node, SpanNode):
            record_unsupported(node.name)
            buf.append(RemovedSpanDelimiter())
            for child in node.children:
                process_inline(child)
            buf.append(RemovedSpanDelimiter())
        else:
            process_inline(node)

    flush_spoken()
    return CompiledSegments(
        segments=tuple(out),
        unsupported_tags=tuple(unsupported),
    )
