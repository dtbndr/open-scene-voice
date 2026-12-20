import re
from pathlib import Path

from scenevoice.synth.openrouter_alignment import (
    WORD_ALIGNMENT_KEYS,
    accept_word_alignment,
)
from scenevoice.synth.provider_registry import (
    ELEVENLABS,
    OPENROUTER,
    provider_for_model,
)

from .read_json_file import read_json_file
from .record_item import RecordItem
from .record_read import RecordRead
from .white_space import WHITE_SPACE_RUN

RECORD_CAP = 32 * 1024 * 1024
RECORD_NAME = "synth_record.json"
_KEYS = {"ordinal", "sha256", "voice", "model", "instruction", "alignment"}
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _name(value: object) -> bool:
    return isinstance(value, str) and WHITE_SPACE_RUN.sub("", value) != ""


def _optional(value: object) -> bool:
    return value is None or isinstance(value, str)


def _item(entry: object, previous: int) -> RecordItem | None:
    if not isinstance(entry, dict):
        return None
    raw_model = entry.get("model")
    spec = provider_for_model(raw_model) if isinstance(raw_model, str) and _name(raw_model) else None
    raw_voice = entry.get("voice")
    is_custom_voice = isinstance(raw_voice, str) and raw_voice.startswith("custom:")
    is_elevenlabs_custom = spec is ELEVENLABS and is_custom_voice
    expected_keys = _KEYS
    if raw_model == "local-custom":
        expected_keys = expected_keys | {"custom_model"}
    if is_custom_voice:
        expected_keys = expected_keys | {"voice_ref_sha256", "voice_ref_text"}
    if is_elevenlabs_custom:
        expected_keys = expected_keys | {"elevenlabs_voice_id"}
    if set(entry) != expected_keys:
        return None
    ordinal, sha256, alignment = entry["ordinal"], entry["sha256"], entry["alignment"]
    if type(ordinal) is not int or ordinal < 1 or ordinal <= previous:
        return None
    if not isinstance(sha256, str) or _SHA256.fullmatch(sha256) is None:
        return None
    model = entry["model"]
    if not (_name(entry["voice"]) and _name(model) and _optional(entry["instruction"])):
        return None
    voice = entry["voice"]
    custom_model: str | None = None
    if model == "local-custom":
        if not _name(entry["custom_model"]):
            return None
        custom_model = entry["custom_model"]
    voice_ref_sha256: str | None = None
    voice_ref_text: str | None = None
    if is_custom_voice:
        raw_ref_sha = entry["voice_ref_sha256"]
        if not isinstance(raw_ref_sha, str) or _SHA256.fullmatch(raw_ref_sha) is None:
            return None
        raw_ref_text = entry["voice_ref_text"]
        if raw_ref_text is not None and not isinstance(raw_ref_text, str):
            return None
        voice_ref_sha256 = raw_ref_sha
        voice_ref_text = raw_ref_text
    elevenlabs_voice_id: str | None = None
    if is_elevenlabs_custom:
        raw_el_id = entry["elevenlabs_voice_id"]
        if not _name(raw_el_id) or not raw_el_id.isprintable():
            return None
        elevenlabs_voice_id = raw_el_id
    characters: str | None = None
    if alignment is not None:
        if not isinstance(alignment, dict):
            return None
        if spec is OPENROUTER:
            if set(alignment) != WORD_ALIGNMENT_KEYS:
                return None
            accepted = accept_word_alignment(
                alignment["text"], alignment["words"], strict_word_keys=True
            )
            if isinstance(accepted, str):
                return None
            characters = accepted.text
        elif spec is not None and spec is not ELEVENLABS:
            return None
        else:
            letters = alignment.get("characters")
            if not isinstance(letters, list) or not all(isinstance(letter, str) for letter in letters):
                return None
            characters = "".join(letters)
    return RecordItem(
        ordinal,
        sha256,
        voice,
        model,
        entry["instruction"],
        characters,
        custom_model,
        voice_ref_sha256,
        voice_ref_text,
        elevenlabs_voice_id,
    )


def read_record(directory: Path, key_file: Path | None) -> RecordRead:
    """`synth_record.json` read bounded (32 MiB) through the no-follow helper: fixed keys only, one flat pass.

    `none` when absent, `unreadable` for any wrong shape, over-cap or malformed file. Ordinals must be positive and
    strictly increasing, as the CLI's own parser requires.
    """
    read = read_json_file(directory, RECORD_NAME, RECORD_CAP, key_file)
    if read.state != "ok":
        return RecordRead(read.state)
    document = read.value
    scenes = document.get("scenes") if isinstance(document, dict) and set(document) == {"scenes"} else None
    if not isinstance(scenes, list):
        return RecordRead("unreadable")
    items: list[RecordItem] = []
    previous = 0
    for entry in scenes:
        parsed = _item(entry, previous)
        if parsed is None:
            return RecordRead("unreadable")
        items.append(parsed)
        previous = parsed.ordinal
    return RecordRead("ok", tuple(items))
