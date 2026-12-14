from dataclasses import dataclass

from scenevoice.synth.alignment import SceneAlignment


@dataclass(frozen=True)
class RecordEntry:
    """One scene's entry in synth_record.json (the six contract fields plus optional custom_model)."""

    ordinal: int
    sha256: str
    voice: str
    model: str
    instruction: str | None
    alignment: SceneAlignment | None
    custom_model: str | None = None
