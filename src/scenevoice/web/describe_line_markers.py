from .align_price import ALIGN_PRICE_USD_PER_AUDIO_SECOND
from .audio_scan import AudioScan
from .classify_line_markers import classify_line_markers
from .listen_scenes import listen_scenes
from .planned_scene import PlannedScene
from .record_read import RecordRead
from .timings_read import TimingsRead


def describe_line_markers(
    scenes: tuple[PlannedScene, ...], audio: AudioScan, record: RecordRead, timings: TimingsRead
) -> dict[str, object]:
    """The `line_markers` object: state, the stale scene numbers and the estimate of scenes align would listen to.

    `listen_scenes` is what `--aligner openrouter` would transcribe, for every voice; the `aligner=None` echo is a
    deliberate upper bound (the CLI keeps local voices local without the flag). `audio_seconds` is the total length of the
    voiced scenes (None when a header could not be read) and `hosted_price_usd_per_second` the recorded price, for the estimate.

    Without a plan (no usable script) no scene can be judged: a readable file is reported stale with no scene list.
    """
    state, stale = classify_line_markers(tuple(scene.ordinal for scene in scenes), timings, audio.hashes)
    if not scenes and state == "fresh":
        state = "stale"
    return {
        "state": state,
        "stale_scenes": list(stale),
        "listen_scenes": listen_scenes(scenes, record, audio.hashes),
        "audio_seconds": audio_seconds(scenes, audio),
        "hosted_price_usd_per_second": ALIGN_PRICE_USD_PER_AUDIO_SECOND,
    }


def audio_seconds(scenes: tuple[PlannedScene, ...], audio: AudioScan) -> float | None:
    """Total playing time of the voiced plan scenes (an upper bound for the estimate), or None when any duration could not be read."""
    voiced = [scene.ordinal for scene in scenes if scene.ordinal in audio.hashes]
    if any(ordinal not in audio.seconds for ordinal in voiced):
        return None
    return sum(audio.seconds[ordinal] for ordinal in voiced)
