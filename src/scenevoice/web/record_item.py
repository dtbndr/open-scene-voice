from dataclasses import dataclass


@dataclass(frozen=True)
class RecordItem:
    """One scene's entry of `synth_record.json` as the web reads it; `characters` is the joined alignment or None."""

    ordinal: int
    sha256: str
    voice: str
    model: str
    instruction: str | None
    characters: str | None
    custom_model: str | None = None
    voice_ref_sha256: str | None = None
    voice_ref_text: str | None = None
    elevenlabs_voice_id: str | None = None
