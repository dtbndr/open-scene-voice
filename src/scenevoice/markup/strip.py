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
                lines[-1].append(LiteralSegment(parts[0]))
            for part in parts[1:]:
                lines.append([LiteralSegment(part)] if part else [])
        else:
            lines[-1].append(seg)
    return lines


def _normalize_line(line: list[StripSegment]) -> tuple[bool, str]:
    if not any(isinstance(seg, (RemovedPointCue, RemovedSpanDelimiter)) for seg in line):
        return (True, "".join(seg.text for seg in line if isinstance(seg, LiteralSegment)))

    coalesced: list[StripSegment] = []
    for seg in line:
        if isinstance(seg, LiteralSegment) and coalesced and isinstance(coalesced[-1], LiteralSegment):
            coalesced[-1] = LiteralSegment(coalesced[-1].text + seg.text)
        else:
            coalesced.append(seg)

    if all(_is_hws_only(seg.text) for seg in coalesced if isinstance(seg, LiteralSegment)):
        return (False, "")

    items: list[str | _Boundary] = []
    for seg in coalesced:
        if isinstance(seg, LiteralSegment):
            if _is_hws_only(seg.text):
                if items and isinstance(items[-1], _Boundary):
                    items[-1].had_hws = True
                else:
                    items.append(_Boundary(had_hws=True, has_point_cue=False))
            else:
                items.append(seg.text)
        else:
            is_point = isinstance(seg, RemovedPointCue)
            if items and isinstance(items[-1], _Boundary):
                items[-1].has_point_cue = items[-1].has_point_cue or is_point
            else:
                items.append(_Boundary(had_hws=False, has_point_cue=is_point))

    for idx, item in enumerate(items):
        if not isinstance(item, _Boundary):
            continue
        if idx > 0 and isinstance(items[idx - 1], str):
            left_raw = items[idx - 1]
            assert isinstance(left_raw, str)
            left_trimmed = left_raw.rstrip(_HWS_CHARS)
            if len(left_trimmed) != len(left_raw):
                item.had_hws = True
                items[idx - 1] = left_trimmed
        if idx + 1 < len(items) and isinstance(items[idx + 1], str):
            right_raw = items[idx + 1]
            assert isinstance(right_raw, str)
            right_trimmed = right_raw.lstrip(_HWS_CHARS)
            if len(right_trimmed) != len(right_raw):
                item.had_hws = True
                items[idx + 1] = right_trimmed

    out: list[str] = []
    for idx, item in enumerate(items):
        if isinstance(item, str):
            out.append(item)
            continue
        if idx == 0 or idx == len(items) - 1:
            continue
        left = items[idx - 1]
        right = items[idx + 1]
        assert isinstance(left, str) and isinstance(right, str)
        if right[0] in _ATTACHING_PUNCT:
            continue
        if item.had_hws or (
            item.has_point_cue and _is_word_char(left[-1]) and _is_word_char(right[0])
        ):
            out.append(" ")
    return (True, "".join(out))


def normalize_segments(segments: Sequence[StripSegment]) -> str:
    """Normalize a stream of literal text and removed markup boundaries.

    Reusable by dialect compilers that keep some tags as literals and strip
    unsupported point cues or span delimiters.
    """
    lines = _split_into_lines(segments)
    has_trailing_nl = len(lines) > 1 and not lines[-1]
    content_lines = lines[:-1] if has_trailing_nl else lines

    kept_lines: list[str] = []
    saw_dropped = False
    for line in content_lines:
        kept, rendered = _normalize_line(line)
        if not kept:
            saw_dropped = True
            continue
        if saw_dropped and rendered == "" and kept_lines and kept_lines[-1] == "":
            saw_dropped = False
            continue
        kept_lines.append(rendered)
        saw_dropped = False

    joined = "\n".join(kept_lines)
    return f"{joined}\n" if has_trailing_nl else joined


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
