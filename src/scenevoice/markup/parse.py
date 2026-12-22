"""Portable SceneVoice markup AST parser and strict validator."""

from __future__ import annotations

import re
from dataclasses import dataclass

DEFAULT_PAUSE_MS = 500
MIN_PAUSE_MS = 100
MAX_PAUSE_MS = 3000

PAUSE_PRESETS: dict[str, int] = {
    "short": 300,
    "medium": 500,
    "long": 1000,
}

VOCAL_CUES: frozenset[str] = frozenset(
    {
        "breath",
        "sigh",
        "gasp",
        "laugh",
        "chuckle",
        "cough",
        "clear-throat",
    }
)

DELIVERY_SPANS: frozenset[str] = frozenset(
    {
        "whisper",
        "soft",
        "slow",
        "fast",
        "emphasis",
    }
)

_PAUSE_MS_RE = re.compile(r"^(?:0|[1-9][0-9]*)ms$")
_PAUSE_S_RE = re.compile(r"^(?:0|[1-9][0-9]*)(?:\.[0-9]{1,3})?s$")


@dataclass(frozen=True)
class TextNode:
    text: str


@dataclass(frozen=True)
class PauseNode:
    ms: int


@dataclass(frozen=True)
class CueNode:
    name: str


InlineNode = TextNode | PauseNode | CueNode


@dataclass(frozen=True)
class SpanNode:
    name: str
    children: tuple[InlineNode, ...]


MarkupNode = TextNode | PauseNode | CueNode | SpanNode


@dataclass(frozen=True)
class MarkupError:
    message: str
    rel_line: int


def _parse_pause(raw: str, rel_line: int) -> PauseNode | MarkupError:
    if raw == "pause":
        return PauseNode(DEFAULT_PAUSE_MS)
    arg = raw[len("pause:") :]
    if arg in PAUSE_PRESETS:
        return PauseNode(PAUSE_PRESETS[arg])
    if _PAUSE_MS_RE.match(arg):
        ms = int(arg[:-2])
    elif _PAUSE_S_RE.match(arg):
        body = arg[:-1]
        if "." in body:
            whole_str, frac_str = body.split(".", 1)
            ms = int(whole_str) * 1000 + int(frac_str.ljust(3, "0"))
        else:
            ms = int(body) * 1000
    else:
        return MarkupError(f"Invalid pause syntax '{{{{{raw}}}}}'", rel_line)
    if ms < MIN_PAUSE_MS or ms > MAX_PAUSE_MS:
        return MarkupError(
            f"Pause duration '{arg}' out of range ({MIN_PAUSE_MS}ms-{MAX_PAUSE_MS}ms)",
            rel_line,
        )
    return PauseNode(ms)


def _has_speakable_text(nodes: list[InlineNode] | list[MarkupNode]) -> bool:
    for node in nodes:
        if isinstance(node, TextNode) and node.text.strip():
            return True
        if isinstance(node, SpanNode):
            return True
    return False


def parse_markup(text: str) -> tuple[MarkupNode, ...] | MarkupError:
    """Parse and strictly validate SceneVoice markup.

    Lines are counted strictly on "\\n" (never str.splitlines()).
    Returns a tuple of AST nodes on success, or a structured MarkupError with
    an exact 0-based rel_line offset on failure.
    """
    top_nodes: list[MarkupNode] = []
    open_span: tuple[str, int, list[InlineNode]] | None = None
    text_buf: list[str] = []
    first_tag_line: int | None = None

    def flush_text() -> None:
        if not text_buf:
            return
        chunk = "".join(text_buf)
        text_buf.clear()
        if open_span is not None:
            open_span[2].append(TextNode(chunk))
        else:
            top_nodes.append(TextNode(chunk))

    def emit_inline(node: InlineNode) -> None:
        if open_span is not None:
            open_span[2].append(node)
        else:
            top_nodes.append(node)

    i = 0
    n = len(text)
    rel_line = 0

    while i < n:
        if text.startswith(r"\{{", i):
            text_buf.append("{{")
            i += 3
            continue
        if text.startswith(r"\}}", i):
            text_buf.append("}}")
            i += 3
            continue
        if text.startswith("{{", i):
            flush_text()
            tag_line = rel_line
            if first_tag_line is None:
                first_tag_line = tag_line
            start = i + 2
            end_brace = text.find("}}", start)
            nl = text.find("\n", start)
            if nl != -1 and (end_brace == -1 or nl < end_brace):
                return MarkupError("Newline inside markup tag '{{...}}'", tag_line)
            if end_brace == -1:
                return MarkupError("Unclosed markup tag '{{'", tag_line)
            raw = text[start:end_brace]
            if "{{" in raw:
                return MarkupError("Unclosed markup tag '{{'", tag_line)
            i = end_brace + 2

            if raw.startswith("/"):
                name = raw[1:]
                if name not in DELIVERY_SPANS:
                    return MarkupError(f"Unknown closing tag '{{{{{raw}}}}}'", tag_line)
                if open_span is None:
                    return MarkupError(
                        f"Stray closing tag '{{{{{raw}}}}}' with no matching opening tag",
                        tag_line,
                    )
                open_name, open_line, span_children = open_span
                if open_name != name:
                    return MarkupError(
                        f"Mismatched closing tag '{{{{{raw}}}}}' for open '{{{{{open_name}}}}}'",
                        tag_line,
                    )
                if not _has_speakable_text(span_children):
                    return MarkupError(
                        f"Delivery span '{{{{{open_name}}}}}' has no speakable text",
                        open_line,
                    )
                top_nodes.append(SpanNode(open_name, tuple(span_children)))
                open_span = None
            elif raw == "pause" or raw.startswith("pause:"):
                parsed_pause = _parse_pause(raw, tag_line)
                if isinstance(parsed_pause, MarkupError):
                    return parsed_pause
                emit_inline(parsed_pause)
            elif raw in VOCAL_CUES:
                emit_inline(CueNode(raw))
            elif raw in DELIVERY_SPANS:
                if open_span is not None:
                    return MarkupError(
                        f"Nested delivery span '{{{{{raw}}}}}' inside '{{{{{open_span[0]}}}}}'",
                        tag_line,
                    )
                open_span = (raw, tag_line, [])
            else:
                return MarkupError(f"Unknown or malformed markup tag '{{{{{raw}}}}}'", tag_line)
            continue

        if text.startswith("}}", i):
            return MarkupError("Stray unescaped '}}' without matching '{{'", rel_line)

        ch = text[i]
        text_buf.append(ch)
        if ch == "\n":
            rel_line += 1
        i += 1

    flush_text()

    if open_span is not None:
        return MarkupError(
            f"Unclosed delivery span '{{{{{open_span[0]}}}}}'",
            open_span[1],
        )

    if not _has_speakable_text(top_nodes):
        return MarkupError(
            "No speakable text remains after stripping markup",
            first_tag_line if first_tag_line is not None else 0,
        )

    return tuple(top_nodes)
