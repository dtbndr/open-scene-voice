from dataclasses import dataclass


@dataclass(frozen=True)
class LineTiming:
    """One sentence of a scene body and its start in ms (None when unmatched).

    `first_word_unheard` marks a start taken from a later word because the first one was not heard.
    """

    text: str
    start_ms: int | None
    first_word_unheard: bool = False
