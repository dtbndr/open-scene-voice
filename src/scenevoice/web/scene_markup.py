"""Markup-aware expected text and display helpers for web Review/Align parity."""

from __future__ import annotations

from collections.abc import Sequence

from scenevoice.markup import (
    MarkupError,
    MarkupNode,
    compile_markup,
    parse_markup,
    strip_nodes,
    supports_native_pauses,
)


def expected_record_text_from_nodes(nodes: Sequence[MarkupNode], model: str) -> str:
    """Mirror align route_record: compiled text for native-pause models, stripped otherwise."""
    if supports_native_pauses(model):
        return compile_markup(nodes, model).text
    return strip_nodes(nodes)


def expected_record_text(body: str, model: str) -> str | None:
    """Expected synth_record alignment text for body+model, or None on MarkupError."""
    parsed = parse_markup(body)
    if isinstance(parsed, MarkupError):
        return None
    return expected_record_text_from_nodes(parsed, model)


def stripped_scene_text(body: str) -> str:
    """Clean stripped spoken text for display, falling back to raw body on MarkupError."""
    parsed = parse_markup(body)
    if isinstance(parsed, MarkupError):
        return body
    return strip_nodes(parsed)
