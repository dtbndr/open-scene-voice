from dataclasses import dataclass


@dataclass(frozen=True)
class Alignment:
    """Per-character timings from a provider, already contract-valid.

    The adapter that produces it enforces validity; consumers neither validate nor repair.
    """

    characters: tuple[str, ...]
    character_start_times_seconds: tuple[float, ...]
    character_end_times_seconds: tuple[float, ...]


@dataclass(frozen=True)
class WordTiming:
    """One word's timing interval in seconds, already contract-valid."""

    text: str
    start: float
    end: float


@dataclass(frozen=True)
class WordAlignment:
    """Per-word timings from a provider alongside the synthesized scene text."""

    text: str
    words: tuple[WordTiming, ...]


SceneAlignment = Alignment | WordAlignment
