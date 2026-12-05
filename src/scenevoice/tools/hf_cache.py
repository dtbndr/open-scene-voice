"""Shared Hugging Face Hub cache lookup for local tools (Kokoro and Qwen)."""

from collections.abc import Callable, Mapping
from pathlib import Path


def hf_hub_cache(environ: Mapping[str, str]) -> Path:
    """Resolve the Hugging Face Hub cache directory from `environ`."""
    hub = environ.get("HF_HUB_CACHE", "").strip()
    if hub:
        return Path(hub)
    hf_home = environ.get("HF_HOME", "").strip()
    if hf_home:
        return Path(hf_home) / "hub"
    xdg = environ.get("XDG_CACHE_HOME", "").strip()
    if xdg and Path(xdg).is_absolute():
        return Path(xdg) / "huggingface" / "hub"
    home = environ.get("HOME", "").strip() or environ.get("USERPROFILE", "").strip()
    base_home = Path(home) if home and Path(home).is_absolute() else Path.home()
    return base_home / ".cache" / "huggingface" / "hub"


def find_hf_snapshot(
    environ: Mapping[str, str],
    repo_id: str,
    *,
    is_valid: Callable[[Path], bool],
) -> Path | None:
    """Locate a cached snapshot directory for `repo_id` (`org/name`) that satisfies `is_valid`."""
    repo = hf_hub_cache(environ) / f"models--{repo_id.replace('/', '--')}"
    if not repo.is_dir():
        return None
    ref_main = repo / "refs" / "main"
    if ref_main.is_file():
        rev = ref_main.read_text(encoding="utf-8", errors="replace").strip()
        if rev and "/" not in rev and "\\" not in rev and ":" not in rev and ".." not in rev and rev != ".":
            snap = repo / "snapshots" / rev
            if snap.is_dir() and is_valid(snap):
                return snap
    snapshots_dir = repo / "snapshots"
    if not snapshots_dir.is_dir():
        return None
    for snap in sorted(snapshots_dir.iterdir()):
        if snap.is_dir() and is_valid(snap):
            return snap
    return None
