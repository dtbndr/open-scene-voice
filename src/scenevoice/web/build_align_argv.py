import os
from pathlib import Path


def build_align_argv(plan_file: Path, directory: Path, aligner: str | None = None) -> list[str]:
    """The arguments (after the interpreter prefix) of `align`: `--progress json`, `--aligner` when named, the counted plan file, the project folder, absolute.

    The plan file and the folder stay the last two items.
    """
    chosen = [] if aligner is None else ["--aligner", aligner]
    return ["align", "--progress", "json", *chosen, os.path.abspath(plan_file), os.path.abspath(directory)]
