from .record_item import RecordItem


def common_settings(items: tuple[RecordItem, ...]) -> dict[str, str | None] | None:
    """The voice, model and instruction every entry shares, or None with no entries or when they disagree."""
    settings = {
        (
            i.voice,
            i.model,
            i.instruction,
            i.custom_model,
            i.voice_ref_sha256,
            i.voice_ref_text,
            i.elevenlabs_voice_id,
        )
        for i in items
    }
    if len(settings) != 1:
        return None
    voice, model, instruction, _, _, _, _ = settings.pop()
    return {"voice": voice, "model": model, "instruction": instruction}
