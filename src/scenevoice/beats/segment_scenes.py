from scenevoice.align.split_sentences import split_sentences
from scenevoice.markup import strip_markup
from scenevoice.validation.scene import Scene


def segment_scenes(scenes: list[Scene]) -> list[list[str]]:
    """Return, per scene, the clean spoken sentence segments of its body."""
    return [split_sentences(strip_markup(scene.body)) if scene.body.strip() else [] for scene in scenes]
