"""Safe streaming model setup, tar validation, and espeak-ng-data staging."""

from __future__ import annotations

import os
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from http.client import HTTPException, HTTPMessage
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import IO

from scenevoice_local.discovery import (
    DEFAULT_TTS_PACK_NAME,
    PACK_BY_NAME,
    BuiltinTtsPack,
    ModelDiscoveryError,
    asr_ready,
    discover_tts_model,
)
from scenevoice_local.paths import (
    ESPEAK_MARKER_FILES,
    ESPEAK_MAX_PATH_LEN,
    asr_models_dir,
    espeak_data_dir,
    espeak_ready,
    read_config,
    resolve_data_dir,
    tts_models_dir,
    write_config,
)

ALLOWED_INITIAL_HOSTS: frozenset[str] = frozenset({"github.com"})
ALLOWED_REDIRECT_HOSTS: frozenset[str] = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "codeload.github.com",
})
MAX_REDIRECTS: int = 5
DOWNLOAD_CHUNK_BYTES: int = 64 * 1024
DOWNLOAD_TIMEOUT_SECONDS: float = 60.0
MAX_DOWNLOAD_BYTES: int = 512 * 1024 * 1024
MAX_TAR_MEMBERS: int = 2000
MAX_EXTRACTED_BYTES: int = 768 * 1024 * 1024


class SetupError(RuntimeError):
    """Raised when setup validation, download, extraction, or staging fails."""


@dataclass(frozen=True)
class SetupResult:
    data_dir: Path
    tts_pack: str
    tts_model_id: str
    tts_downloaded: bool
    espeak_staged: bool
    asr_downloaded: bool
    asr_skipped: bool
    default_tts: str


def _validate_url(url: str, *, allowed_hosts: frozenset[str], require_release_path: bool = False) -> None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise SetupError(f"Only https:// URLs are allowed for setup downloads, got: {url!r}")
    host = (parsed.hostname or "").lower()
    if host not in allowed_hosts:
        raise SetupError(f"Download host {host!r} is not allowlisted")
    if require_release_path and "/releases/" not in parsed.path:
        raise SetupError(f"Initial download URL must be a github.com release URL: {url!r}")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler enforcing HTTPS-only allowlisted hosts and a redirect cap."""

    max_redirections = MAX_REDIRECTS

    def __init__(self, *, max_redirects: int = MAX_REDIRECTS) -> None:
        self._max_redirects = max_redirects
        self._redirect_count = 0

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        self._redirect_count += 1
        if self._redirect_count > self._max_redirects:
            raise SetupError(f"Exceeded maximum redirects ({self._max_redirects})")
        _validate_url(resolved, allowed_hosts=ALLOWED_REDIRECT_HOSTS)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def download_archive(
    url: str,
    dest_dir: Path,
    *,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    max_redirects: int = MAX_REDIRECTS,
    timeout: float = DOWNLOAD_TIMEOUT_SECONDS,
    https_handler: urllib.request.BaseHandler | None = None,
) -> Path:
    """Stream an HTTPS-allowlisted archive in 64 KiB chunks into a sibling temp file."""
    _validate_url(url, allowed_hosts=ALLOWED_INITIAL_HOSTS, require_release_path=True)
    dest_dir.mkdir(parents=True, exist_ok=True)
    director = urllib.request.OpenerDirector()
    director.add_handler(https_handler if https_handler is not None else urllib.request.HTTPSHandler())
    director.add_handler(_SafeRedirectHandler(max_redirects=max_redirects))
    director.add_handler(urllib.request.HTTPDefaultErrorHandler())
    director.add_handler(urllib.request.HTTPErrorProcessor())

    req = urllib.request.Request(url, headers={"User-Agent": "scenevoice-local"})
    tmp_path: Path | None = None
    try:
        with director.open(req, timeout=timeout) as resp:
            fd, tmp_name = tempfile.mkstemp(dir=dest_dir, prefix=".download.", suffix=".tmp")
            tmp_path = Path(tmp_name)
            with os.fdopen(fd, "wb") as out:
                written = 0
                while chunk := resp.read(DOWNLOAD_CHUNK_BYTES):
                    written += len(chunk)
                    if written > max_bytes:
                        raise SetupError(f"Download exceeded {max_bytes} bytes limit: {url}")
                    out.write(chunk)
    except (urllib.error.URLError, HTTPException, OSError, TimeoutError) as exc:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise SetupError(f"Failed to download {url}: {exc}") from exc
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path


def _validate_tar_members(
    members: list[tarfile.TarInfo], dest_root: Path, *, max_members: int, max_extracted_bytes: int
) -> None:
    if len(members) > max_members:
        raise SetupError(f"Archive contains {len(members)} members (max {max_members})")
    total_bytes = 0
    for member in members:
        if member.issym() or member.islnk():
            raise SetupError(f"Archive contains forbidden link member: {member.name!r}")
        if member.ischr() or member.isblk() or member.isfifo() or not (member.isreg() or member.isdir()):
            raise SetupError(f"Archive contains forbidden member type: {member.name!r}")
        name = member.name
        if not name or "\x00" in name:
            raise SetupError(f"Archive contains invalid member name: {name!r}")
        is_abs = (
            name.startswith(("/", "\\"))
            or PurePosixPath(name).is_absolute()
            or PureWindowsPath(name).is_absolute()
            or (len(name) >= 2 and name[1] == ":")
        )
        parts = [part for part in name.replace("\\", "/").split("/") if part]
        resolved = (dest_root / PurePosixPath(*parts)).resolve() if parts else dest_root
        if is_abs or ".." in parts or not resolved.is_relative_to(dest_root):
            raise SetupError(f"Archive member escapes target directory: {name!r}")
        if member.size < 0:
            raise SetupError(f"Archive member has negative size: {name!r}")
        total_bytes += member.size
        if total_bytes > max_extracted_bytes:
            raise SetupError(f"Archive extracted size exceeds {max_extracted_bytes} bytes limit")


def extract_tar_archive(
    archive_path: Path,
    extract_dir: Path,
    *,
    max_members: int = MAX_TAR_MEMBERS,
    max_extracted_bytes: int = MAX_EXTRACTED_BYTES,
) -> Path:
    """Pre-inspect all TarInfo members and safely extract regular files and directories."""
    extract_dir.mkdir(parents=True, exist_ok=True)
    dest_root = extract_dir.resolve()
    try:
        with tarfile.open(archive_path, mode="r:*") as tf:
            members = tf.getmembers()
            _validate_tar_members(members, dest_root, max_members=max_members, max_extracted_bytes=max_extracted_bytes)
            written_total = 0
            for member in members:
                parts = [part for part in member.name.replace("\\", "/").split("/") if part]
                if not parts:
                    continue
                target = dest_root / PurePosixPath(*parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, target.open("wb") as out:
                    while chunk := src.read(DOWNLOAD_CHUNK_BYTES):
                        written_total += len(chunk)
                        if written_total > max_extracted_bytes:
                            raise SetupError(f"Archive extracted size exceeds {max_extracted_bytes} bytes limit")
                        out.write(chunk)
    except SetupError:
        raise
    except (tarfile.TarError, OSError) as exc:
        raise SetupError(f"Failed to extract archive {archive_path}: {exc}") from exc
    return extract_dir


def _atomic_replace_dir(src: Path, dst: Path) -> None:
    """Atomically swap src directory into dst using a sibling .old backup (POSIX + Windows safe)."""
    if not dst.exists() and not dst.is_symlink():
        os.rename(src, dst)
        return
    backup = dst.parent / f".{dst.name}.old.{os.getpid()}.{uuid.uuid4().hex[:8]}"
    os.rename(dst, backup)
    try:
        os.rename(src, dst)
    except Exception:
        if not dst.exists() and (backup.exists() or backup.is_symlink()):
            os.rename(backup, dst)
        raise
    if backup.is_symlink() or backup.is_file():
        backup.unlink(missing_ok=True)
    else:
        shutil.rmtree(backup, ignore_errors=True)


def _stage_espeak_data(data_dir: Path, *, force: bool) -> bool:
    if not force and espeak_ready(data_dir):
        return False
    try:
        import espeakng_loader
    except ImportError as exc:
        raise SetupError(f"espeakng_loader is required to stage espeak-ng-data: {exc}") from exc
    src_dir = Path(espeakng_loader.get_data_path())
    if not src_dir.is_dir():
        raise SetupError(f"espeakng_loader data path does not exist: {src_dir}")
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(dir=data_dir, prefix=".espeak-ng-data.tmp."))
    try:
        shutil.copytree(src_dir, tmp_dir, symlinks=False, dirs_exist_ok=True)
        missing = [m for m in ESPEAK_MARKER_FILES if not (tmp_dir / m).is_file()]
        if missing:
            raise SetupError(f"Staged espeak-ng-data is missing marker files: {', '.join(missing)}")
        _atomic_replace_dir(tmp_dir, espeak_data_dir(data_dir))
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    if not espeak_ready(data_dir):
        raise SetupError(f"espeak-ng-data failed readiness check at {espeak_data_dir(data_dir)}")
    return True


def _install_tts_pack(
    data_dir: Path, pack: BuiltinTtsPack, *, force: bool, https_handler: urllib.request.BaseHandler | None
) -> bool:
    models_root = tts_models_dir(data_dir)
    target_dir = models_root / pack.dir_name
    if not force and target_dir.is_dir():
        try:
            discover_tts_model(target_dir)
            return False
        except ModelDiscoveryError:
            pass
    models_root.mkdir(parents=True, exist_ok=True)
    archive_path: Path | None = None
    extract_dir = Path(tempfile.mkdtemp(dir=models_root, prefix=f".{pack.dir_name}.tmp."))
    try:
        archive_path = download_archive(pack.url, models_root, https_handler=https_handler)
        extract_tar_archive(archive_path, extract_dir)
        entries = list(extract_dir.iterdir())
        candidate_dir = entries[0] if len(entries) == 1 and entries[0].is_dir() else extract_dir
        try:
            discover_tts_model(candidate_dir)
        except ModelDiscoveryError as exc:
            raise SetupError(f"Downloaded TTS pack {pack.name!r} failed validation: {exc}") from exc
        _atomic_replace_dir(candidate_dir, target_dir)
    finally:
        if archive_path is not None:
            archive_path.unlink(missing_ok=True)
        if extract_dir.exists():
            shutil.rmtree(extract_dir, ignore_errors=True)
    return True


def _setup_asr_model(data_dir: Path, *, force: bool) -> bool:
    if not force and asr_ready(data_dir):
        return False
    try:
        import faster_whisper
    except ImportError as exc:
        raise SetupError(f"faster_whisper is required to download ASR model: {exc}") from exc
    asr_dir = asr_models_dir(data_dir)
    asr_dir.mkdir(parents=True, exist_ok=True)
    try:
        faster_whisper.download_model("base.en", cache_dir=str(asr_dir))
    except Exception as exc:
        raise SetupError(f"Failed to download faster-whisper base.en model: {exc}") from exc
    if not asr_ready(data_dir):
        raise SetupError(f"ASR model failed readiness check after download in {asr_dir}")
    return True


def run_setup(
    *,
    data_dir: str | Path | None = None,
    tts: str = DEFAULT_TTS_PACK_NAME,
    skip_asr: bool = False,
    force: bool = False,
    https_handler: urllib.request.BaseHandler | None = None,
) -> SetupResult:
    """Download/validate TTS pack, stage espeak-ng-data, optionally cache Whisper base.en, and update config."""
    if tts not in PACK_BY_NAME:
        raise SetupError(f"Unknown TTS pack {tts!r}; expected one of: {', '.join(PACK_BY_NAME)}")
    pack = PACK_BY_NAME[tts]
    resolved_data_dir = resolve_data_dir(data_dir)
    if pack.requires_espeak:
        espeak_resolved = espeak_data_dir(resolved_data_dir).resolve()
        if len(str(espeak_resolved)) > ESPEAK_MAX_PATH_LEN:
            raise SetupError(
                f"Resolved espeak-ng-data path is {len(str(espeak_resolved))} chars (max {ESPEAK_MAX_PATH_LEN}): "
                f"{espeak_resolved}. Set SCENEVOICE_LOCAL_DATA_DIR to a shorter directory."
            )
    tts_downloaded = _install_tts_pack(resolved_data_dir, pack, force=force, https_handler=https_handler)
    espeak_staged = _stage_espeak_data(resolved_data_dir, force=force) if pack.requires_espeak else False
    asr_downloaded = False if skip_asr else _setup_asr_model(resolved_data_dir, force=force)
    cfg = read_config(resolved_data_dir)
    cfg["default_tts"] = pack.dir_name
    write_config(resolved_data_dir, cfg)
    return SetupResult(
        data_dir=resolved_data_dir,
        tts_pack=pack.name,
        tts_model_id=pack.dir_name,
        tts_downloaded=tts_downloaded,
        espeak_staged=espeak_staged,
        asr_downloaded=asr_downloaded,
        asr_skipped=skip_asr,
        default_tts=pack.dir_name,
    )
