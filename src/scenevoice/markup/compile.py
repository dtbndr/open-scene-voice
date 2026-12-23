"""Per-model dialect compiler for SceneVoice portable markup."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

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
    _normalize_segments_with_mask,
    strip_nodes,
)

_COARSE_PAUSE_THRESHOLD_MS = 700
_HWS_CHARS = (" ", "\t")
_NORM_WS = " \t\n"


@dataclass(frozen=True)
class CompiledMarkup:
    text: str
    unsupported_tags: tuple[str, ...]


@dataclass(frozen=True)
class CompiledSpokenMap:
    compiled_text: str
    stripped_text: str
    unsupported_tags: tuple[str, ...]
    spoken_offset_map: Mapping[int, int]


@dataclass(frozen=True)
class MarkupCapabilities:
    native_pauses: bool
    cues: tuple[str, ...]
    spans: tuple[str, ...]


def model_markup_capabilities(model: str) -> MarkupCapabilities:
    """Return the markup capabilities supported natively by model."""
    dialect = _MODEL_DIALECTS.get(model, _STRIP_ALL_DIALECT)
    return MarkupCapabilities(
        native_pauses=dialect.pause_mode != "strip",
        cues=tuple(dialect.cues.keys()),
        spans=tuple(dialect.spans.keys()) if dialect.span_mode != "strip" else (),
    )


@dataclass(frozen=True)
class _Dialect:
    pause_mode: Literal["coarse", "break_ms", "strip"]
    short_pause: str = ""
    long_pause: str = ""
    cues: Mapping[str, str] = field(default_factory=dict)
    span_mode: Literal["bracket_reset", "xml_pair", "strip"] = "strip"
    spans: Mapping[str, str] = field(default_factory=dict)


_GEMINI_DIALECT = _Dialect(
    pause_mode="coarse",
    short_pause="<short pause>",
    long_pause="<long pause>",
    cues={
        "breath": "<breath>",
        "sigh": "<sigh>",
        "gasp": "<gasp>",
        "laugh": "<laugh>",
        "chuckle": "<chuckle>",
        "cough": "<cough>",
        "clear-throat": "<throat-clearing>",
    },
    span_mode="strip",
)

_ELEVEN_FLASH_DIALECT = _Dialect(
    pause_mode="break_ms",
    cues={},
    span_mode="strip",
)

_ELEVEN_V4_DIALECT = _Dialect(
    pause_mode="coarse",
    short_pause="[pause]",
    long_pause="[long pause]",
    cues={
        "breath": "[breath]",
        "sigh": "[sighs]",
        "gasp": "[gasp]",
        "laugh": "[laughs]",
        "chuckle": "[chuckles]",
        "cough": "[coughs]",
        "clear-throat": "[clears throat]",
    },
    span_mode="bracket_reset",
    spans={
        "whisper": "[whispers]",
        "soft": "[softly]",
        "slow": "[slowly]",
        "fast": "[rushed]",
        "emphasis": "[emphasized]",
    },
)

_FISH_S3_PRO_DIALECT = _Dialect(
    pause_mode="coarse",
    short_pause="[pause]",
    long_pause="[long pause]",
    cues={
        "breath": "[breath]",
        "sigh": "[sigh]",
        "gasp": "[gasping]",
        "laugh": "[laughing]",
        "chuckle": "[chuckling]",
        "cough": "[cough]",
        "clear-throat": "[clear throat]",
    },
    span_mode="xml_pair",
    spans={
        "whisper": "whisper",
        "soft": "soft",
        "slow": "slow",
        "fast": "fast",
        "emphasis": "emphasis",
    },
)

_STRIP_ALL_DIALECT = _Dialect(
    pause_mode="strip",
    cues={},
    span_mode="strip",
)

_MODEL_DIALECTS: dict[str, _Dialect] = {
    "google/gemini-3.8-flash-tts": _GEMINI_DIALECT,
    "google/gemini-3.8-flash-lite-tts": _GEMINI_DIALECT,
    "eleven_flash_v2_5": _ELEVEN_FLASH_DIALECT,
    "eleven_v4": _ELEVEN_V4_DIALECT,
    "fish-audio/s3-pro": _FISH_S3_PRO_DIALECT,
}


def _format_break_ms(ms: int) -> str:
    whole, rem = divmod(ms, 1000)
    if rem == 0:
        sec = str(whole)
    else:
        frac = f"{rem:03d}".rstrip("0")
        sec = f"{whole}.{frac}"
    return f'<break time="{sec}s" />'


def _has_spoken_text(nodes: Sequence[MarkupNode]) -> bool:
    for node in nodes:
        if isinstance(node, TextNode) and node.text.strip():
            return True
        if isinstance(node, SpanNode) and any(
            isinstance(child, TextNode) and child.text.strip() for child in node.children
        ):
            return True
    return False


def _mask_to_segments(text: str, mask: Sequence[bool]) -> list[LiteralSegment]:
    if not text:
        return []
    out: list[LiteralSegment] = []
    run_start = 0
    run_flag = mask[0]
    for idx in range(1, len(text)):
        if mask[idx] != run_flag:
            out.append(LiteralSegment(text[run_start:idx], spoken=run_flag))
            run_start = idx
            run_flag = mask[idx]
    out.append(LiteralSegment(text[run_start:], spoken=run_flag))
    return out


def _parse_or_nodes(text_or_nodes: str | Sequence[MarkupNode]) -> Sequence[MarkupNode]:
    if isinstance(text_or_nodes, str):
        parsed = parse_markup(text_or_nodes)
        if isinstance(parsed, MarkupError):
            raise ValueError(f"line {parsed.rel_line}: {parsed.message}")
        return parsed
    return text_or_nodes


def _compile_inline(
    node: InlineNode,
    dialect: _Dialect,
    segments: list[StripSegment],
    unsupported: list[str],
    seen_unsupported: set[str],
) -> None:
    if isinstance(node, TextNode):
        segments.append(LiteralSegment(node.text, spoken=True))
        return
    if isinstance(node, PauseNode):
        if dialect.pause_mode == "coarse":
            token = dialect.short_pause if node.ms <= _COARSE_PAUSE_THRESHOLD_MS else dialect.long_pause
            segments.append(LiteralSegment(token, spoken=False))
        elif dialect.pause_mode == "break_ms":
            segments.append(LiteralSegment(_format_break_ms(node.ms), spoken=False))
        else:
            segments.append(RemovedPointCue())
            if "pause" not in seen_unsupported:
                seen_unsupported.add("pause")
                unsupported.append("pause")
        return
    cue_token = dialect.cues.get(node.name)
    if cue_token is not None:
        segments.append(LiteralSegment(cue_token, spoken=False))
    else:
        segments.append(RemovedPointCue())
        if node.name not in seen_unsupported:
            seen_unsupported.add(node.name)
            unsupported.append(node.name)


def _compile_nodes_with_mask(
    nodes: Sequence[MarkupNode],
    model: str,
) -> tuple[str, tuple[bool, ...], tuple[str, ...]]:
    dialect = _MODEL_DIALECTS.get(model, _STRIP_ALL_DIALECT)
    segments: list[StripSegment] = []
    unsupported: list[str] = []
    seen_unsupported: set[str] = set()

    for idx, node in enumerate(nodes):
        if isinstance(node, SpanNode):
            span_token = dialect.spans.get(node.name)
            if span_token is None or dialect.span_mode == "strip":
                if node.name not in seen_unsupported:
                    seen_unsupported.add(node.name)
                    unsupported.append(node.name)
                segments.append(RemovedSpanDelimiter())
                for child in node.children:
                    _compile_inline(child, dialect, segments, unsupported, seen_unsupported)
                segments.append(RemovedSpanDelimiter())
                continue

            inner_segments: list[StripSegment] = []
            for child in node.children:
                _compile_inline(child, dialect, inner_segments, unsupported, seen_unsupported)
            inner_text, inner_mask = _normalize_segments_with_mask(inner_segments)

            if dialect.span_mode == "xml_pair":
                segments.append(LiteralSegment(f"<{span_token}>", spoken=False))
                segments.extend(_mask_to_segments(inner_text, inner_mask))
                segments.append(LiteralSegment(f"</{span_token}>", spoken=False))
            else:
                lead = "" if inner_text.startswith(_HWS_CHARS) else " "
                if _has_spoken_text(nodes[idx + 1 :]):
                    trail = "" if inner_text.endswith(_HWS_CHARS) else " "
                    closing = f"{trail}[normal]"
                else:
                    closing = ""
                segments.append(LiteralSegment(f"{span_token}{lead}", spoken=False))
                segments.extend(_mask_to_segments(inner_text, inner_mask))
                if closing:
                    segments.append(LiteralSegment(closing, spoken=False))
        else:
            _compile_inline(node, dialect, segments, unsupported, seen_unsupported)

    compiled_text, spoken_mask = _normalize_segments_with_mask(segments)
    return compiled_text, spoken_mask, tuple(unsupported)


def compile_markup(
    text_or_nodes: str | Sequence[MarkupNode],
    model: str,
) -> CompiledMarkup:
    """Compile SceneVoice markup to a target model's native dialect.

    Unsupported tags are stripped cleanly using the shared segment normalizer
    and reported as canonical tag family names deduplicated in first-seen order.
    """
    nodes = _parse_or_nodes(text_or_nodes)
    compiled_text, _, unsupported_tags = _compile_nodes_with_mask(nodes, model)
    return CompiledMarkup(
        text=compiled_text,
        unsupported_tags=unsupported_tags,
    )


def compile_with_spoken_map(
    text_or_nodes: str | Sequence[MarkupNode],
    model: str,
) -> CompiledSpokenMap:
    """Compile markup and map every non-whitespace stripped index to its compiled index."""
    nodes = _parse_or_nodes(text_or_nodes)
    compiled_text, spoken_mask, unsupported_tags = _compile_nodes_with_mask(nodes, model)
    stripped_text = strip_nodes(nodes)

    stripped_indices = [i for i, ch in enumerate(stripped_text) if ch not in _NORM_WS]
    compiled_indices = [
        i
        for i, (ch, is_spoken) in enumerate(zip(compiled_text, spoken_mask, strict=True))
        if is_spoken and ch not in _NORM_WS
    ]
    assert len(stripped_indices) == len(compiled_indices)
    spoken_offset_map = MappingProxyType(dict(zip(stripped_indices, compiled_indices, strict=True)))
    return CompiledSpokenMap(
        compiled_text=compiled_text,
        stripped_text=stripped_text,
        unsupported_tags=unsupported_tags,
        spoken_offset_map=spoken_offset_map,
    )
