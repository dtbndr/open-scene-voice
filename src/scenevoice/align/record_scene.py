from scenevoice.align.match_scene import match_scene
from scenevoice.align.scene_timings import SceneTimings
from scenevoice.align.seconds_to_ms import seconds_to_ms
from scenevoice.align.sentence_offsets import sentence_offsets
from scenevoice.align.split_sentences import split_sentences
from scenevoice.align.word_tokens import word_tokens
from scenevoice.markup import compile_with_spoken_map, strip_markup
from scenevoice.pack import LineTiming
from scenevoice.synth import PlanScene, SceneAlignment, WordAlignment


def _element_index(lengths: list[int], offset: int) -> int:
    """Index of the first element whose cumulative length exceeds the offset."""
    total = 0
    for index, length in enumerate(lengths):
        total += length
        if total > offset:
            return index
    raise IndexError(offset)


def record_scene(
    scene: PlanScene,
    sha256: str,
    alignment: SceneAlignment,
    model: str | None = None,
) -> SceneTimings | str:
    """Line starts from a record alignment; a one-line reason (no scene prefix) on overflow.

    Precondition: alignment text equals the expected compiled/stripped text for scene.body
    (checked by the caller).
    """
    if isinstance(alignment, WordAlignment):
        stripped_text = strip_markup(scene.body)
        sentences = split_sentences(stripped_text)
        heard: list[tuple[str, float]] = []
        for word in alignment.words:
            if seconds_to_ms(word.start) is None:
                return "alignment start time is not representable in milliseconds"
            heard.extend((token, word.start) for token in word_tokens(word.text))
        matches = match_scene(sentences, heard)
        lines = [
            LineTiming(text, *match)
            for text, match in zip(sentences, matches, strict=True)
        ]
        return SceneTimings(scene.ordinal, sha256, lines)
    if model is not None:
        compiled_map = compile_with_spoken_map(scene.body, model)
        stripped_text = compiled_map.stripped_text
        spoken_offset_map = compiled_map.spoken_offset_map
    else:
        stripped_text = strip_markup(scene.body)
        spoken_offset_map = None
    sentences = split_sentences(stripped_text)
    lengths = [len(element) for element in alignment.characters]
    offsets = sentence_offsets(stripped_text)
    lines = []
    for text, offset in zip(sentences, offsets, strict=True):
        if not word_tokens(text):
            lines.append(LineTiming(text, None))
            continue
        projected = spoken_offset_map[offset] if spoken_offset_map is not None else offset
        index = _element_index(lengths, projected)
        start_ms = seconds_to_ms(alignment.character_start_times_seconds[index])
        if start_ms is None:
            return "alignment start time is not representable in milliseconds"
        lines.append(LineTiming(text, start_ms))
    return SceneTimings(scene.ordinal, sha256, lines)
