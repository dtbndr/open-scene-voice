from collections.abc import Mapping

from scenevoice.tools.whisper import find_whisper


def aligner_ready(environ: Mapping[str, str]) -> bool:
    """True when local line timing has its tools: `whisper-cli` and its model file.

    Presence only, nothing is run. A not-ready aligner is a plain failure of `--aligner local`, never a paid call.
    """
    return not isinstance(find_whisper(environ), str)
