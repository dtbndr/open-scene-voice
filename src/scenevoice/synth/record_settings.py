from dataclasses import dataclass


@dataclass(frozen=True)
class RecordSettings:
    """The settings a record entry is written under."""

    voice: str
    model: str
    instruction: str | None
    custom_model: str | None = None
    voice_ref_sha256: str | None = None
    voice_ref_text: str | None = None
    elevenlabs_voice_id: str | None = None
