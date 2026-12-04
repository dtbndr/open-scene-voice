from typing import Protocol

from scenevoice.synth.provider_registry import provider_for_model


class HasModel(Protocol):
    """A record entry (`RecordEntry` for align, `RecordItem` for the web): anything carrying its model id."""

    @property
    def model(self) -> str: ...


def routes_local(entry_or_model: str | HasModel) -> bool:
    """True when the record entry's model (or a model id) belongs to a provider that aligns locally.

    The one predicate for "this scene never goes to hosted transcription": `align`'s route_record
    and the web client's listen_scenes both read it (paid call without confirm).
    """
    model = entry_or_model if isinstance(entry_or_model, str) else entry_or_model.model
    spec = provider_for_model(model)
    return spec is not None and spec.local_alignment
