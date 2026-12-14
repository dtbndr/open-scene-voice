from scenevoice.keys.key_names import KEY_NAMES


def key_status(raw: dict[str, str]) -> dict[str, dict[str, bool]]:
    """Per-name saved flag in KEY_NAMES order; a blank value is not saved.
    All keys are secrets, so values are never emitted."""
    status: dict[str, dict[str, bool]] = {}
    for name in KEY_NAMES:
        value = raw.get(name, "")
        status[name] = {"saved": value.strip() != ""}
    return status
