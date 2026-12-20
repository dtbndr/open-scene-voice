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
    raw_model = item.get("model")
    if not isinstance(raw_model, str) or is_text_blank(raw_model):
        return None
    spec = provider_for_model(raw_model)
    if spec is None:
        return None
    raw_voice = item.get("voice")
    is_custom_voice = isinstance(raw_voice, str) and raw_voice.startswith("custom:")
    is_elevenlabs_custom = spec is ELEVENLABS and is_custom_voice
    expected_keys = _KEYS
    if raw_model == "local-custom":
        expected_keys = expected_keys | {"custom_model"}
    if is_custom_voice:
        expected_keys = expected_keys | {"voice_ref_sha256", "voice_ref_text"}
    if is_elevenlabs_custom:
        expected_keys = expected_keys | {"elevenlabs_voice_id"}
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
    if instruction is not None and not isinstance(instruction, str):
        return None
    custom_model: str | None = None
    if model == "local-custom":
        raw_custom = item["custom_model"]
        if not isinstance(raw_custom, str) or is_text_blank(raw_custom):
            return None
        custom_model = raw_custom
    voice_ref_sha256: str | None = None
    voice_ref_text: str | None = None
    if is_custom_voice:
        raw_ref_sha = item["voice_ref_sha256"]
        if not isinstance(raw_ref_sha, str) or _SHA256.fullmatch(raw_ref_sha) is None:
            return None
        raw_ref_text = item["voice_ref_text"]
        if raw_ref_text is not None and not isinstance(raw_ref_text, str):
            return None
        voice_ref_sha256 = raw_ref_sha
        voice_ref_text = raw_ref_text
    elevenlabs_voice_id: str | None = None
    if is_elevenlabs_custom:
        raw_el_id = item["elevenlabs_voice_id"]
        if not isinstance(raw_el_id, str) or is_text_blank(raw_el_id) or not raw_el_id.isprintable():
            return None
        elevenlabs_voice_id = raw_el_id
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
    return RecordEntry(
        ordinal,
        sha256,
        voice,
        model,
        instruction,
        alignment,
        custom_model,
        voice_ref_sha256,
        voice_ref_text,
        elevenlabs_voice_id,
    )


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
