from .record_item import RecordItem


def common_settings(items: tuple[RecordItem, ...]) -> dict[str, str | None] | None:
    """The voice, model, language, instruction and optional model_ref every entry shares, or None with no entries or when they disagree."""
    settings = {(i.voice, i.model, i.language, i.instruction, i.model_ref) for i in items}
    if len(settings) != 1:
        return None
    voice, model, language, instruction, model_ref = settings.pop()
    result: dict[str, str | None] = {"voice": voice, "model": model, "language": language, "instruction": instruction}
    if model_ref is not None:
        result["model_ref"] = model_ref
    return result
