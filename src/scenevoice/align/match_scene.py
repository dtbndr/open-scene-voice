from scenevoice.align.match_constants import MATCH_THRESHOLD
from scenevoice.align.matched_indexes import matched_indexes
from scenevoice.align.seconds_to_ms import seconds_to_ms
from scenevoice.align.word_tokens import word_tokens


def match_scene(
    sentences: list[str], heard: list[tuple[str, float]]
) -> list[tuple[int | None, bool]]:
    """Return one (start_ms, first_word_unheard) per sentence, matching the whole scene at once.

    The flag is True when the sentence has a start but its first word was not matched, so the start may be late.
    """
    script: list[str] = []
    owners: list[int] = []
    begins: list[int] = []
    for index, sentence in enumerate(sentences):
        begins.append(len(script))
        tokens = word_tokens(sentence)
        script.extend(tokens)
        owners.extend([index] * len(tokens))
    matched = matched_indexes(script, [token for token, _ in heard])
    totals = [0] * len(sentences)
    hits = [0] * len(sentences)
    first: dict[int, int] = {}
    for position, owner in enumerate(owners):
        totals[owner] += 1
        if position in matched:
            hits[owner] += 1
            first.setdefault(owner, position)
    result: list[tuple[int | None, bool]] = []
    for index in range(len(sentences)):
        start = None
        if totals[index] and hits[index] * 100 >= totals[index] * MATCH_THRESHOLD:
            start = seconds_to_ms(heard[matched[first[index]]][1])
        unheard = start is not None and first[index] != begins[index]
        result.append((start, unheard))
    return result
