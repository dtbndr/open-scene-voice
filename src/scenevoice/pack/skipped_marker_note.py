def skipped_marker_note(ordinal: int, line: int) -> str:
    """The NOTE for a skipped marker; line 0 is the scene marker."""
    if line == 0:
        return f"scenevoice pack: NOTE scene {ordinal}: scene marker skipped, clip shorter than one frame"
    return f"scenevoice pack: NOTE scene {ordinal} line {line}: marker skipped, no free frame"
