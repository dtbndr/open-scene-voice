from dataclasses import dataclass

from scenevoice.synth.alignment import SceneAlignment


@dataclass(frozen=True)
class RecordEntry:
    """One scene's entry in synth_record.json (six base fields plus optional custom_model and custom-voice provenance)."""

    ordinal: int
    sha256: str
    voice: str
    model: str
    instruction: str | None
    alignment: SceneAlignment | None
    custom_model: str | None = None
    voice_ref_sha256: str | None = None
    voice_ref_text: str | None = None
    elevenlabs_voice_id: str | None = None
