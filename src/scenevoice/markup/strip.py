"""Clean-stripping normalizer for SceneVoice portable markup."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .parse import (
    CueNode,
    MarkupError,
    MarkupNode,
    PauseNode,
    SpanNode,
    TextNode,
    parse_markup,
)

_HWS_CHARS = " \t"
_ATTACHING_PUNCT = frozenset(".,!?;:)]}")
_WORD_CHAR_RE = re.compile(r"\w")


@dataclass(frozen=True)
class LiteralSegment:
    text: str
    spoken: bool = True


@dataclass(frozen=True)
class RemovedPointCue:
    pass


@dataclass(frozen=True)
class RemovedSpanDelimiter:
    pass


StripSegment = LiteralSegment | RemovedPointCue | RemovedSpanDelimiter


@dataclass
class _Boundary:
    had_hws: bool
    has_point_cue: bool


@dataclass
class _TextChunk:
    text: str
    mask: list[bool]


def _is_hws_only(text: str) -> bool:
    return all(ch in _HWS_CHARS for ch in text)


def _is_word_char(ch: str) -> bool:
    return _WORD_CHAR_RE.fullmatch(ch) is not None


def _split_into_lines(segments: Sequence[StripSegment]) -> list[list[StripSegment]]:
    lines: list[list[StripSegment]] = [[]]
    for seg in segments:
        if isinstance(seg, LiteralSegment):
            parts = seg.text.split("\n")
            if parts[0]:
                lines[-1].append(LiteralSegment(parts[0], spoken=seg.spoken))
            for part in parts[1:]:
                lines.append([LiteralSegment(part, spoken=seg.spoken)] if part else [])
        else:
            lines[-1].append(seg)
    return lines


def _normalize_line_with_mask(line: list[StripSegment]) -> tuple[bool, str, list[bool]]:
    if not any(isinstance(seg, (RemovedPointCue, RemovedSpanDelimiter)) for seg in line):
        text = "".join(seg.text for seg in line if isinstance(seg, LiteralSegment))
        mask = [seg.spoken for seg in line if isinstance(seg, LiteralSegment) for _ in seg.text]
        return (True, text, mask)

    coalesced: list[_TextChunk | RemovedPointCue | RemovedSpanDelimiter] = []
    for seg in line:
        if isinstance(seg, LiteralSegment):
            seg_mask = [seg.spoken] * len(seg.text)
            if coalesced and isinstance(coalesced[-1], _TextChunk):
                coalesced[-1].text += seg.text
                coalesced[-1].mask.extend(seg_mask)
            else:
                coalesced.append(_TextChunk(seg.text, seg_mask))
        else:
            coalesced.append(seg)

    if all(_is_hws_only(seg.text) for seg in coalesced if isinstance(seg, _TextChunk)):
        return (False, "", [])

    items: list[_TextChunk | _Boundary] = []
    for entry in coalesced:
        if isinstance(entry, _TextChunk):
            if _is_hws_only(entry.text):
                if items and isinstance(items[-1], _Boundary):
                    items[-1].had_hws = True
                else:
                    items.append(_Boundary(had_hws=True, has_point_cue=False))
            else:
                items.append(entry)
        else:
            is_point = isinstance(entry, RemovedPointCue)
            if items and isinstance(items[-1], _Boundary):
                items[-1].has_point_cue = items[-1].has_point_cue or is_point
            else:
                items.append(_Boundary(had_hws=False, has_point_cue=is_point))

    for idx, item in enumerate(items):
        if not isinstance(item, _Boundary):
            continue
        if idx > 0 and isinstance(items[idx - 1], _TextChunk):
            left_chunk = items[idx - 1]
            assert isinstance(left_chunk, _TextChunk)
            left_trimmed = left_chunk.text.rstrip(_HWS_CHARS)
            if len(left_trimmed) != len(left_chunk.text):
                item.had_hws = True
                items[idx - 1] = _TextChunk(left_trimmed, left_chunk.mask[: len(left_trimmed)])
        if idx + 1 < len(items) and isinstance(items[idx + 1], _TextChunk):
            right_chunk = items[idx + 1]
            assert isinstance(right_chunk, _TextChunk)
            right_trimmed = right_chunk.text.lstrip(_HWS_CHARS)
            if len(right_trimmed) != len(right_chunk.text):
                item.had_hws = True
                trim_n = len(right_chunk.text) - len(right_trimmed)
                items[idx + 1] = _TextChunk(right_trimmed, right_chunk.mask[trim_n:])

    out_text: list[str] = []
    out_mask: list[bool] = []
    for idx, item in enumerate(items):
        if isinstance(item, _TextChunk):
            out_text.append(item.text)
            out_mask.extend(item.mask)
            continue
        if idx == 0 or idx == len(items) - 1:
            continue
        left = items[idx - 1]
        right = items[idx + 1]
        assert isinstance(left, _TextChunk) and isinstance(right, _TextChunk)
        if right.text[0] in _ATTACHING_PUNCT:
            continue
        if item.had_hws or (
            item.has_point_cue and _is_word_char(left.text[-1]) and _is_word_char(right.text[0])
        ):
            out_text.append(" ")
            out_mask.append(False)
    return (True, "".join(out_text), out_mask)


def _normalize_segments_with_mask(segments: Sequence[StripSegment]) -> tuple[str, tuple[bool, ...]]:
    """Normalize segments and propagate a per-character spoken mask."""
    lines = _split_into_lines(segments)
    has_trailing_nl = len(lines) > 1 and not lines[-1]
    content_lines = lines[:-1] if has_trailing_nl else lines

    kept_lines: list[tuple[str, list[bool]]] = []
    saw_dropped = False
    for line in content_lines:
        kept, rendered, mask = _normalize_line_with_mask(line)
        if not kept:
            saw_dropped = True
            continue
        if saw_dropped and rendered == "" and kept_lines and kept_lines[-1][0] == "":
            saw_dropped = False
            continue
        kept_lines.append((rendered, mask))
        saw_dropped = False

    out_parts: list[str] = []
    out_mask: list[bool] = []
    for idx, (rendered, mask) in enumerate(kept_lines):
        if idx > 0:
            out_parts.append("\n")
            out_mask.append(False)
        out_parts.append(rendered)
        out_mask.extend(mask)
    if has_trailing_nl:
        out_parts.append("\n")
        out_mask.append(False)
    return ("".join(out_parts), tuple(out_mask))


def normalize_segments(segments: Sequence[StripSegment]) -> str:
    """Normalize a stream of literal text and removed markup boundaries.

    Reusable by dialect compilers that keep some tags as literals and strip
    unsupported point cues or span delimiters.
    """
    return _normalize_segments_with_mask(segments)[0]


def strip_nodes(nodes: Sequence[MarkupNode]) -> str:
    """Strip all markup nodes down to clean speakable text."""
    segments: list[StripSegment] = []
    for node in nodes:
        if isinstance(node, TextNode):
            segments.append(LiteralSegment(node.text))
        elif isinstance(node, (PauseNode, CueNode)):
            segments.append(RemovedPointCue())
        elif isinstance(node, SpanNode):
            segments.append(RemovedSpanDelimiter())
            for child in node.children:
                if isinstance(child, TextNode):
                    segments.append(LiteralSegment(child.text))
                else:
                    segments.append(RemovedPointCue())
            segments.append(RemovedSpanDelimiter())
    return normalize_segments(segments)


def strip_markup(text: str) -> str:
    """Parse and strip all SceneVoice markup from text."""
    parsed = parse_markup(text)
    if isinstance(parsed, MarkupError):
        raise ValueError(f"line {parsed.rel_line}: {parsed.message}")
    return strip_nodes(parsed)
