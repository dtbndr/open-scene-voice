"""Pure leaf package for SceneVoice portable markup (Tier 1 & Tier 2)."""

from .compile import CompiledMarkup, compile_markup
from .parse import (
    DEFAULT_PAUSE_MS,
    DELIVERY_SPANS,
    MAX_PAUSE_MS,
    MIN_PAUSE_MS,
    PAUSE_PRESETS,
    VOCAL_CUES,
    CueNode,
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
    strip_markup,
    strip_nodes,
)

__all__ = [
    "CompiledMarkup",
    "CueNode",
    "DEFAULT_PAUSE_MS",
    "DELIVERY_SPANS",
    "InlineNode",
    "LiteralSegment",
    "MAX_PAUSE_MS",
    "MIN_PAUSE_MS",
    "MarkupError",
    "MarkupNode",
    "PAUSE_PRESETS",
    "PauseNode",
    "RemovedPointCue",
    "RemovedSpanDelimiter",
    "SpanNode",
    "StripSegment",
    "TextNode",
    "VOCAL_CUES",
    "compile_markup",
    "normalize_segments",
    "parse_markup",
    "strip_markup",
    "strip_nodes",
]
