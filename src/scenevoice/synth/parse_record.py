import re

from scenevoice.synth.accept_alignment import accept_alignment
from scenevoice.synth.alignment import SceneAlignment
from scenevoice.synth.decode_json_document import decode_json_document
from scenevoice.synth.is_text_blank import is_text_blank
from scenevoice.synth.openrouter_alignment import (
    WORD_ALIGNMENT_KEYS,
    accept_word_alignment,
)
from scenevoice.synth.provider_registry import (
    ELEVENLABS,
    OPENROUTER,
    provider_for_model,
)
from scenevoice.synth.record_entry import RecordEntry
from scenevoice.validation import Violation

_RULE = "synth-record"
_MESSAGE = (
    "synth_record.json is not a valid synth record "
    "(delete it to regenerate without a settings check)"
)
_KEYS = frozenset(
    {"ordinal", "sha256", "voice", "model", "instruction", "alignment"}
)
_ALIGNMENT_KEYS = frozenset(
    {"characters", "character_start_times_seconds", "character_end_times_seconds"}
)
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _entry(item: object, previous: int) -> RecordEntry | None:
    if not isinstance(item, dict):
        return None
    expected_keys = _KEYS | {"custom_model"} if item.get("model") == "local-custom" else _KEYS
    if set(item) != expected_keys:
        return None
    ordinal, sha256, voice, model = (item[k] for k in ("ordinal", "sha256", "voice", "model"))
    instruction = item["instruction"]
    if type(ordinal) is not int or ordinal < 1 or ordinal <= previous:
        return None
    if not isinstance(sha256, str) or _SHA256.fullmatch(sha256) is None:
        return None
    if not isinstance(voice, str) or is_text_blank(voice):
        return None
    if not isinstance(model, str) or is_text_blank(model):
        return None
    spec = provider_for_model(model)
    if spec is None:
        return None
    if instruction is not None and not isinstance(instruction, str):
        return None
    custom_model: str | None = None
    if model == "local-custom":
        raw_custom = item["custom_model"]
        if not isinstance(raw_custom, str) or is_text_blank(raw_custom):
            return None
        custom_model = raw_custom
    if instruction is not None and not spec.accepts_instruction:
        return None
    alignment: SceneAlignment | None = None
    if spec is ELEVENLABS:
        raw = item["alignment"]
        if not isinstance(raw, dict) or set(raw) != _ALIGNMENT_KEYS:
            return None
        accepted = accept_alignment(raw)
        if isinstance(accepted, str):
            return None
        alignment = accepted
    elif spec is OPENROUTER:
        raw = item["alignment"]
        if raw is not None:
            if not isinstance(raw, dict) or set(raw) != WORD_ALIGNMENT_KEYS:
                return None
            accepted_word = accept_word_alignment(
                raw["text"], raw["words"], strict_word_keys=True
            )
            if isinstance(accepted_word, str):
                return None
            alignment = accepted_word
    elif item["alignment"] is not None:
        return None
    return RecordEntry(ordinal, sha256, voice, model, instruction, alignment, custom_model)


def parse_record(data: bytes) -> tuple[RecordEntry, ...] | Violation:
    """Strictly parse synth_record.json entries; never raises, never repairs."""
    malformed = Violation(_RULE, _MESSAGE, line=None)
    document = decode_json_document(data)
    if isinstance(document, Violation):
        return malformed
    if not isinstance(document, dict) or set(document) != {"scenes"}:
        return malformed
    scenes = document["scenes"]
    if not isinstance(scenes, list):
        return malformed
    entries: list[RecordEntry] = []
    previous = 0
    for item in scenes:
        entry = _entry(item, previous)
        if entry is None:
            return malformed
        entries.append(entry)
        previous = entry.ordinal
    return tuple(entries)
