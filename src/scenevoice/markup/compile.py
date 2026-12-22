"""Per-model dialect compiler for SceneVoice portable markup."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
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
    normalize_segments,
)

_COARSE_PAUSE_THRESHOLD_MS = 700
_HWS_CHARS = (" ", "\t")


@dataclass(frozen=True)
class CompiledMarkup:
    text: str
    unsupported_tags: tuple[str, ...]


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


def _compile_inline(
    node: InlineNode,
    dialect: _Dialect,
    segments: list[StripSegment],
    unsupported: list[str],
    seen_unsupported: set[str],
) -> None:
    if isinstance(node, TextNode):
        segments.append(LiteralSegment(node.text))
        return
    if isinstance(node, PauseNode):
        if dialect.pause_mode == "coarse":
            token = dialect.short_pause if node.ms <= _COARSE_PAUSE_THRESHOLD_MS else dialect.long_pause
            segments.append(LiteralSegment(token))
        elif dialect.pause_mode == "break_ms":
            segments.append(LiteralSegment(_format_break_ms(node.ms)))
        else:
            segments.append(RemovedPointCue())
            if "pause" not in seen_unsupported:
                seen_unsupported.add("pause")
                unsupported.append("pause")
        return
    cue_token = dialect.cues.get(node.name)
    if cue_token is not None:
        segments.append(LiteralSegment(cue_token))
    else:
        segments.append(RemovedPointCue())
        if node.name not in seen_unsupported:
            seen_unsupported.add(node.name)
            unsupported.append(node.name)


def compile_markup(
    text_or_nodes: str | Sequence[MarkupNode],
    model: str,
) -> CompiledMarkup:
    """Compile SceneVoice markup to a target model's native dialect.

    Unsupported tags are stripped cleanly using the shared segment normalizer
    and reported as canonical tag family names deduplicated in first-seen order.
    """
    nodes: Sequence[MarkupNode]
    if isinstance(text_or_nodes, str):
        parsed = parse_markup(text_or_nodes)
        if isinstance(parsed, MarkupError):
            raise ValueError(f"line {parsed.rel_line}: {parsed.message}")
        nodes = parsed
    else:
        nodes = text_or_nodes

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
            inner_text = normalize_segments(inner_segments)

            if dialect.span_mode == "xml_pair":
                segments.append(LiteralSegment(f"<{span_token}>{inner_text}</{span_token}>"))
            else:
                lead = "" if inner_text.startswith(_HWS_CHARS) else " "
                if _has_spoken_text(nodes[idx + 1 :]):
                    trail = "" if inner_text.endswith(_HWS_CHARS) else " "
                    closing = f"{trail}[normal]"
                else:
                    closing = ""
                segments.append(LiteralSegment(f"{span_token}{lead}{inner_text}{closing}"))
        else:
            _compile_inline(node, dialect, segments, unsupported, seen_unsupported)

    return CompiledMarkup(
        text=normalize_segments(segments),
        unsupported_tags=tuple(unsupported),
    )
