import json
from collections.abc import Sequence

from scenevoice.synth.alignment import WordAlignment
from scenevoice.synth.record_entry import RecordEntry


def _alignment_dict(entry: RecordEntry) -> dict[str, object] | None:
    if entry.alignment is None:
        return None
    if isinstance(entry.alignment, WordAlignment):
        return {
            "text": entry.alignment.text,
            "words": [
                {"text": word.text, "start": word.start, "end": word.end}
                for word in entry.alignment.words
            ],
        }
    return {
        "characters": list(entry.alignment.characters),
        "character_start_times_seconds": list(
            entry.alignment.character_start_times_seconds
        ),
        "character_end_times_seconds": list(
            entry.alignment.character_end_times_seconds
        ),
    }


def _scene_dict(entry: RecordEntry) -> dict[str, object]:
    item: dict[str, object] = {
        "ordinal": entry.ordinal,
        "sha256": entry.sha256,
        "voice": entry.voice,
        "model": entry.model,
        "instruction": entry.instruction,
        "alignment": _alignment_dict(entry),
    }
    if entry.custom_model is not None:
        item["custom_model"] = entry.custom_model
    if entry.voice.startswith("custom:"):
        item["voice_ref_sha256"] = entry.voice_ref_sha256
        item["voice_ref_text"] = entry.voice_ref_text
    if entry.elevenlabs_voice_id is not None:
        item["elevenlabs_voice_id"] = entry.elevenlabs_voice_id
    return item


def serialize_record(entries: Sequence[RecordEntry]) -> bytes:
    """Return the exact bytes of synth_record.json: indent 2, raw non-ASCII, one LF."""
    document = {"scenes": [_scene_dict(entry) for entry in entries]}
    text = json.dumps(document, indent=2, ensure_ascii=False)
    return (text + "\n").encode("utf-8")
