"""Offline P0 and security tests for scenevoice-local safe model setup."""

from __future__ import annotations

import email.message
import http.client
import io
import sys
import tarfile
import types
import urllib.request
import urllib.response
from collections.abc import Callable
from pathlib import Path

import pytest

from scenevoice_local.discovery import (
    ASR_MARKER_FILES,
    ASR_REPO_DIR_NAME,
    PACK_BY_NAME,
    asr_ready,
    discover_tts_model,
)
from scenevoice_local.paths import (
    ESPEAK_MARKER_FILES,
    ESPEAK_MAX_PATH_LEN,
    espeak_data_dir,
    espeak_ready,
    read_config,
    tts_models_dir,
)
from scenevoice_local.setup_models import (
    DOWNLOAD_CHUNK_BYTES,
    SetupError,
    download_archive,
    extract_tar_archive,
    run_setup,
)


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _encode_ld(field_num: int, payload: bytes) -> bytes:
    tag = (field_num << 3) | 2
    return _encode_varint(tag) + _encode_varint(len(payload)) + payload


def _encode_onnx_bytes(metadata: dict[str, str]) -> bytes:
    parts = bytearray()
    parts += _encode_varint((1 << 3) | 0) + _encode_varint(8)
    for key, value in metadata.items():
        entry = _encode_ld(1, key.encode("utf-8")) + _encode_ld(2, value.encode("utf-8"))
        parts += _encode_ld(14, entry)
    return bytes(parts)


def _make_pack_tar_bz2(
    root_name: str,
    metadata: dict[str, str],
    *,
    include_tokens: bool = True,
    include_voices: bool = False,
) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tf:
        files: list[tuple[str, bytes]] = [
            (f"{root_name}/model.onnx", _encode_onnx_bytes(metadata)),
        ]
        if include_tokens:
            files.append((f"{root_name}/tokens.txt", b"a 0\n"))
        if include_voices:
            files.append((f"{root_name}/voices.bin", b"voices"))
        for name, data in files:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class _RecordingStream(io.BytesIO):
    """BytesIO that records read sizes to verify chunked streaming."""

    def __init__(self, payload: bytes) -> None:
        super().__init__(payload)
        self.read_sizes: list[int] = []

    def read(self, size: int | None = -1) -> bytes:
        self.read_sizes.append(-1 if size is None else size)
        return super().read(size)


class _StubHttpsHandler(urllib.request.BaseHandler):
    """Offline urllib handler returning scripted status, headers, and body per URL."""

    def __init__(self, routes: dict[str, tuple[int, dict[str, str], bytes]]) -> None:
        self.routes = routes
        self.requested_urls: list[str] = []
        self.streams: list[_RecordingStream] = []

    def https_open(self, req: urllib.request.Request) -> urllib.response.addinfourl:
        url = req.full_url
        self.requested_urls.append(url)
        if url not in self.routes:
            raise AssertionError(f"Unexpected HTTPS request to {url!r}")
        status, raw_headers, body = self.routes[url]
        headers = email.message.Message()
        for k, v in raw_headers.items():
            headers[k] = v
        stream = _RecordingStream(body)
        self.streams.append(stream)
        resp = urllib.response.addinfourl(stream, headers, url, code=status)
        resp.msg = "OK" if status == 200 else "Redirect"  # type: ignore[attr-defined]
        return resp


def _install_fake_espeak(
    monkeypatch: pytest.MonkeyPatch,
    src_dir: Path,
    *,
    include_markers: bool = True,
) -> None:
    src_dir.mkdir(parents=True, exist_ok=True)
    if include_markers:
        for marker in ESPEAK_MARKER_FILES:
            (src_dir / marker).write_bytes(b"espeak-ok")
    mod = types.ModuleType("espeakng_loader")
    mod.get_data_path = lambda: str(src_dir)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "espeakng_loader", mod)


def _install_fake_faster_whisper(
    monkeypatch: pytest.MonkeyPatch,
    *,
    create_markers: bool = True,
) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    def _download_model(model_size: str, *, cache_dir: str) -> str:
        calls.append((model_size, cache_dir))
        snap = Path(cache_dir) / ASR_REPO_DIR_NAME / "snapshots" / "rev1"
        snap.mkdir(parents=True, exist_ok=True)
        if create_markers:
            for marker in ASR_MARKER_FILES:
                (snap / marker).write_bytes(b"asr-ok")
        return str(snap)

    mod = types.ModuleType("faster_whisper")
    mod.download_model = _download_model  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", mod)
    return calls


# ---------------------------------------------------------------------------
# Security (P2, security: write outside workspace): tar pre-inspection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "bad_member_spec"),
    [
        ("traversal", ("../escape.txt", tarfile.REGTYPE, None)),
        ("absolute", ("/etc/passwd", tarfile.REGTYPE, None)),
        ("symlink", ("kokoro/link", tarfile.SYMTYPE, "/etc/passwd")),
        ("hardlink", ("kokoro/hard", tarfile.LNKTYPE, "kokoro/benign.txt")),
        ("fifo", ("kokoro/pipe", tarfile.FIFOTYPE, None)),
    ],
)
def test_security_tar_preinspection_rejects_malicious_members(
    tmp_path: Path,
    kind: str,
    bad_member_spec: tuple[str, bytes, str | None],
) -> None:
    """P2 (security: write outside workspace): tar pre-inspection rejects traversal, absolute, symlink, hardlink, FIFO before writing."""
    archive = tmp_path / f"bad-{kind}.tar"
    name, mtype, linkname = bad_member_spec
    with tarfile.open(archive, "w") as tf:
        benign = tarfile.TarInfo("kokoro/benign.txt")
        benign.size = 4
        tf.addfile(benign, io.BytesIO(b"safe"))

        bad = tarfile.TarInfo(name)
        bad.type = mtype
        if linkname is not None:
            bad.linkname = linkname
        if mtype == tarfile.REGTYPE:
            bad.size = 3
            tf.addfile(bad, io.BytesIO(b"bad"))
        else:
            tf.addfile(bad)

    extract_dir = tmp_path / "extract"
    extract_dir.mkdir()
    with pytest.raises(SetupError):
        extract_tar_archive(archive, extract_dir)
    # Pre-inspection must fail BEFORE extracting even the preceding benign member.
    assert list(extract_dir.iterdir()) == []


def test_security_tar_preinspection_rejects_member_count_and_size_caps(tmp_path: Path) -> None:
    """P2 (security: write outside workspace): tar pre-inspection enforces member-count and extracted-byte caps before writing."""
    # Exceed member count cap
    many_archive = tmp_path / "many.tar"
    with tarfile.open(many_archive, "w") as tf:
        for idx in range(5):
            info = tarfile.TarInfo(f"pkg/f{idx}.txt")
            info.size = 1
            tf.addfile(info, io.BytesIO(b"x"))

    extract_many = tmp_path / "extract-many"
    extract_many.mkdir()
    with pytest.raises(SetupError):
        extract_tar_archive(many_archive, extract_many, max_members=3)
    assert list(extract_many.iterdir()) == []

    # Exceed extracted bytes cap
    big_archive = tmp_path / "big.tar"
    with tarfile.open(big_archive, "w") as tf:
        info = tarfile.TarInfo("pkg/big.bin")
        info.size = 1024
        tf.addfile(info, io.BytesIO(b"0" * 1024))

    extract_big = tmp_path / "extract-big"
    extract_big.mkdir()
    with pytest.raises(SetupError):
        extract_tar_archive(big_archive, extract_big, max_extracted_bytes=512)
    assert list(extract_big.iterdir()) == []


# ---------------------------------------------------------------------------
# P0 (owner-gated HTTPS-only setup): URL allowlist, redirects, bounded stream
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bad_url", "expected_match"),
    [
        ("http://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-en-v0_19.tar.bz2", "https://"),
        ("https://evil.example/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-en-v0_19.tar.bz2", "not allowlisted"),
        ("https://github.com/k2-fsa/sherpa-onnx/blob/main/README.md", "release URL"),
    ],
)
def test_p0_download_rejects_non_https_and_non_allowlisted_hosts(
    tmp_path: Path,
    bad_url: str,
    expected_match: str,
) -> None:
    """P0 (owner-gated HTTPS-only setup): initial URL must be https:// on github.com releases."""
    handler = _StubHttpsHandler({})
    with pytest.raises(SetupError, match=expected_match):
        download_archive(bad_url, tmp_path, https_handler=handler)
    assert handler.requested_urls == []


def test_p0_download_allows_github_asset_redirects_and_streams_to_sibling_temp(
    tmp_path: Path,
) -> None:
    """P0 (owner-gated HTTPS-only setup): allows allowlisted GitHub asset redirects and streams in 64 KiB chunks."""
    start_url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-en-v0_19.tar.bz2"
    hop1 = "https://objects.githubusercontent.com/asset/1"
    hop2 = "https://release-assets.githubusercontent.com/asset/2"
    payload = b"A" * (DOWNLOAD_CHUNK_BYTES + 123)
    handler = _StubHttpsHandler(
        {
            start_url: (302, {"Location": hop1}, b""),
            hop1: (302, {"Location": hop2}, b""),
            hop2: (200, {}, payload),
        }
    )

    tmp_file = download_archive(start_url, tmp_path, https_handler=handler)
    assert tmp_file.parent == tmp_path
    assert tmp_file.is_file()
    assert tmp_file.read_bytes() == payload
    assert handler.requested_urls == [start_url, hop1, hop2]
    assert all(sz == DOWNLOAD_CHUNK_BYTES for sz in handler.streams[-1].read_sizes)


@pytest.mark.parametrize(
    ("label", "routes", "max_redirects"),
    [
        (
            "http-redirect",
            {
                "https://github.com/org/repo/releases/download/v1/a.tar.bz2": (
                    302,
                    {"Location": "http://objects.githubusercontent.com/a.tar.bz2"},
                    b"",
                ),
            },
            5,
        ),
        (
            "disallowed-host-redirect",
            {
                "https://github.com/org/repo/releases/download/v1/a.tar.bz2": (
                    302,
                    {"Location": "https://evil.example/a.tar.bz2"},
                    b"",
                ),
            },
            5,
        ),
        (
            "too-many-redirects",
            {
                "https://github.com/org/repo/releases/download/v1/a.tar.bz2": (
                    302,
                    {"Location": "https://codeload.github.com/hop1"},
                    b"",
                ),
                "https://codeload.github.com/hop1": (
                    302,
                    {"Location": "https://codeload.github.com/hop2"},
                    b"",
                ),
                "https://codeload.github.com/hop2": (
                    302,
                    {"Location": "https://codeload.github.com/hop3"},
                    b"",
                ),
            },
            2,
        ),
    ],
)
def test_p0_download_rejects_unsafe_or_excessive_redirects(
    tmp_path: Path,
    label: str,
    routes: dict[str, tuple[int, dict[str, str], bytes]],
    max_redirects: int,
) -> None:
    """P0 (owner-gated HTTPS-only setup): rejects non-HTTPS redirects, non-allowlisted redirect hosts, and excessive redirects."""
    dest = tmp_path / label
    dest.mkdir()
    handler = _StubHttpsHandler(routes)
    start_url = "https://github.com/org/repo/releases/download/v1/a.tar.bz2"
    with pytest.raises(SetupError):
        download_archive(start_url, dest, max_redirects=max_redirects, https_handler=handler)
    assert list(dest.iterdir()) == []


def test_p0_download_enforces_max_bytes_and_cleans_temp_file(tmp_path: Path) -> None:
    """P0 (bounded download): aborts streaming download exceeding max_bytes and removes temp file."""
    url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/big.tar.bz2"
    handler = _StubHttpsHandler({url: (200, {}, b"Z" * 2048)})
    with pytest.raises(SetupError):
        download_archive(url, tmp_path, max_bytes=1024, https_handler=handler)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("exc_factory", "expected_exc"),
    [
        (lambda: http.client.IncompleteRead(b"partial", expected=1024), SetupError),
        (lambda: KeyboardInterrupt(), KeyboardInterrupt),
    ],
)
def test_p1_download_cleans_temp_on_incomplete_read_and_keyboard_interrupt(
    tmp_path: Path,
    exc_factory: Callable[[], BaseException],
    expected_exc: type[BaseException],
) -> None:
    """P1: download_archive wraps HTTPException in SetupError and removes temp file on any BaseException."""
    url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/truncated.tar.bz2"

    class _MidStreamFailStream(io.BytesIO):
        def __init__(self) -> None:
            super().__init__(b"first-chunk")
            self._reads = 0

        def read(self, size: int | None = -1) -> bytes:
            self._reads += 1
            if self._reads == 1:
                return super().read(size)
            raise exc_factory()

    class _FailHttpsHandler(urllib.request.BaseHandler):
        def https_open(self, req: urllib.request.Request) -> urllib.response.addinfourl:
            resp = urllib.response.addinfourl(_MidStreamFailStream(), email.message.Message(), req.full_url, code=200)
            resp.msg = "OK"  # type: ignore[attr-defined]
            return resp

    with pytest.raises(expected_exc):
        download_archive(url, tmp_path, https_handler=_FailHttpsHandler())
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# P0: top-level directory unwrapping, atomic swap & failure cleanup
# ---------------------------------------------------------------------------


def test_p0_setup_unwraps_single_root_tar_and_swaps_atomically(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: single-root tar archive unwraps directly into models/tts/<pack-dir> without double-nesting."""
    data_dir = tmp_path / "data"
    kokoro_pack = PACK_BY_NAME["kokoro"]
    tar_bytes = _make_pack_tar_bz2(
        kokoro_pack.dir_name,
        {"model_type": "kokoro", "sample_rate": "24000", "n_speakers": "1", "voice": "en-us"},
        include_voices=True,
    )
    handler = _StubHttpsHandler({kokoro_pack.url: (200, {}, tar_bytes)})
    _install_fake_espeak(monkeypatch, tmp_path / "espeak-src")
    _install_fake_faster_whisper(monkeypatch)

    result = run_setup(data_dir=data_dir, tts="kokoro", https_handler=handler)
    target = tts_models_dir(data_dir) / kokoro_pack.dir_name
    assert result.tts_downloaded is True
    assert result.tts_model_id == kokoro_pack.dir_name
    assert (target / "model.onnx").is_file()
    assert not (target / kokoro_pack.dir_name).exists()
    assert discover_tts_model(target).id == kokoro_pack.dir_name
    assert read_config(data_dir)["default_tts"] == kokoro_pack.dir_name
    # No leftover sibling temp files/dirs under models/tts/
    assert [p.name for p in tts_models_dir(data_dir).iterdir()] == [kokoro_pack.dir_name]


def test_p0_setup_cleans_temp_on_invalid_archive_preserving_existing_pack(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: invalid archive fails validation before swap, cleans temp files/dirs, and preserves existing pack."""
    data_dir = tmp_path / "data"
    kokoro_pack = PACK_BY_NAME["kokoro"]
    # First install a valid pack
    good_tar = _make_pack_tar_bz2(
        kokoro_pack.dir_name,
        {"model_type": "kokoro", "sample_rate": "24000", "n_speakers": "1"},
        include_voices=True,
    )
    _install_fake_espeak(monkeypatch, tmp_path / "espeak-src")
    _install_fake_faster_whisper(monkeypatch)
    run_setup(data_dir=data_dir, tts="kokoro", skip_asr=True, https_handler=_StubHttpsHandler({kokoro_pack.url: (200, {}, good_tar)}))

    # Now attempt --force with an invalid archive missing tokens.txt
    bad_tar = _make_pack_tar_bz2(
        kokoro_pack.dir_name,
        {"model_type": "kokoro", "sample_rate": "24000", "n_speakers": "1"},
        include_tokens=False,
        include_voices=True,
    )
    with pytest.raises(SetupError):
        run_setup(
            data_dir=data_dir,
            tts="kokoro",
            skip_asr=True,
            force=True,
            https_handler=_StubHttpsHandler({kokoro_pack.url: (200, {}, bad_tar)}),
        )

    target = tts_models_dir(data_dir) / kokoro_pack.dir_name
    assert discover_tts_model(target).id == kokoro_pack.dir_name
    assert [p.name for p in tts_models_dir(data_dir).iterdir()] == [kokoro_pack.dir_name]


# ---------------------------------------------------------------------------
# P0: espeak-ng-data staging & early 140-char path-length check
# ---------------------------------------------------------------------------


def test_p0_setup_rejects_espeak_path_over_140_chars_before_download(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: espeak-ng-data path > 140 chars fails fast naming SCENEVOICE_LOCAL_DATA_DIR before downloading."""
    nested = tmp_path
    while len(str((nested / "espeak-ng-data").resolve())) <= ESPEAK_MAX_PATH_LEN:
        nested = nested / ("a" * 25)
    handler = _StubHttpsHandler({})
    _install_fake_espeak(monkeypatch, tmp_path / "espeak-src")
    _install_fake_faster_whisper(monkeypatch)

    with pytest.raises(SetupError, match="SCENEVOICE_LOCAL_DATA_DIR"):
        run_setup(data_dir=nested, tts="kokoro", https_handler=handler)
    assert handler.requested_urls == []


def test_p0_setup_stages_espeak_real_dir_and_verifies_markers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: espeak-ng-data is copied as a real directory (not symlink) and verified for marker files."""
    data_dir = tmp_path / "data"
    kokoro_pack = PACK_BY_NAME["kokoro"]
    tar_bytes = _make_pack_tar_bz2(
        kokoro_pack.dir_name,
        {"model_type": "kokoro", "sample_rate": "24000", "n_speakers": "1"},
        include_voices=True,
    )
    espeak_src = tmp_path / "espeak-src"
    _install_fake_espeak(monkeypatch, espeak_src, include_markers=True)
    _install_fake_faster_whisper(monkeypatch)

    result = run_setup(
        data_dir=data_dir,
        tts="kokoro",
        skip_asr=True,
        https_handler=_StubHttpsHandler({kokoro_pack.url: (200, {}, tar_bytes)}),
    )
    staged = espeak_data_dir(data_dir)
    assert result.espeak_staged is True
    assert staged.is_dir() and not staged.is_symlink()
    assert espeak_ready(data_dir) is True

    # Missing marker in espeak source must raise SetupError
    bad_espeak = tmp_path / "bad-espeak"
    _install_fake_espeak(monkeypatch, bad_espeak, include_markers=False)
    with pytest.raises(SetupError):
        run_setup(
            data_dir=data_dir,
            tts="kokoro",
            skip_asr=True,
            force=True,
            https_handler=_StubHttpsHandler({kokoro_pack.url: (200, {}, tar_bytes)}),
        )


# ---------------------------------------------------------------------------
# P0: idempotent re-run, --force, --skip-asr, ASR check & pack preservation
# ---------------------------------------------------------------------------


def test_p0_setup_idempotent_rerun_force_skip_asr_and_preserves_other_packs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: setup is idempotent, respects --force and --skip-asr, updates default_tts, and keeps cached packs."""
    data_dir = tmp_path / "data"
    kokoro_pack = PACK_BY_NAME["kokoro"]
    piper_pack = PACK_BY_NAME["piper"]
    kokoro_tar = _make_pack_tar_bz2(
        kokoro_pack.dir_name,
        {"model_type": "kokoro", "sample_rate": "24000", "n_speakers": "1"},
        include_voices=True,
    )
    piper_tar = _make_pack_tar_bz2(
        piper_pack.dir_name,
        {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"},
    )
    _install_fake_espeak(monkeypatch, tmp_path / "espeak-src")
    asr_calls = _install_fake_faster_whisper(monkeypatch)

    # 1. Initial setup: downloads kokoro + stages espeak + downloads ASR
    h1 = _StubHttpsHandler({kokoro_pack.url: (200, {}, kokoro_tar)})
    r1 = run_setup(data_dir=data_dir, tts="kokoro", https_handler=h1)
    assert r1.tts_downloaded is True
    assert r1.espeak_staged is True
    assert r1.asr_downloaded is True
    assert r1.asr_skipped is False
    assert asr_ready(data_dir) is True
    assert len(asr_calls) == 1
    assert asr_calls[0][0] == "base.en"

    # 2. Idempotent re-run: skips TTS and ASR downloads
    h2 = _StubHttpsHandler({})
    r2 = run_setup(data_dir=data_dir, tts="kokoro", https_handler=h2)
    assert r2.tts_downloaded is False
    assert r2.espeak_staged is False
    assert r2.asr_downloaded is False
    assert h2.requested_urls == []
    assert len(asr_calls) == 1

    # 3. --force re-downloads TTS, re-stages espeak, re-downloads ASR
    h3 = _StubHttpsHandler({kokoro_pack.url: (200, {}, kokoro_tar)})
    r3 = run_setup(data_dir=data_dir, tts="kokoro", force=True, https_handler=h3)
    assert r3.tts_downloaded is True
    assert r3.espeak_staged is True
    assert r3.asr_downloaded is True
    assert len(h3.requested_urls) == 1
    assert len(asr_calls) == 2

    # 4. Install piper with --skip-asr: updates default_tts, keeps kokoro cached, skips ASR
    h4 = _StubHttpsHandler({piper_pack.url: (200, {}, piper_tar)})
    r4 = run_setup(data_dir=data_dir, tts="piper", skip_asr=True, https_handler=h4)
    assert r4.tts_downloaded is True
    assert r4.asr_downloaded is False
    assert r4.asr_skipped is True
    assert r4.default_tts == piper_pack.dir_name
    assert read_config(data_dir)["default_tts"] == piper_pack.dir_name
    assert len(asr_calls) == 2
    assert (tts_models_dir(data_dir) / kokoro_pack.dir_name / "model.onnx").is_file()
    assert (tts_models_dir(data_dir) / piper_pack.dir_name / "model.onnx").is_file()


def test_p0_setup_fails_when_asr_download_leaves_incomplete_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: setup verifies asr_ready() after faster_whisper.download_model and raises SetupError if incomplete."""
    data_dir = tmp_path / "data"
    kokoro_pack = PACK_BY_NAME["kokoro"]
    kokoro_tar = _make_pack_tar_bz2(
        kokoro_pack.dir_name,
        {"model_type": "kokoro", "sample_rate": "24000", "n_speakers": "1"},
        include_voices=True,
    )
    _install_fake_espeak(monkeypatch, tmp_path / "espeak-src")
    _install_fake_faster_whisper(monkeypatch, create_markers=False)

    with pytest.raises(SetupError):
        run_setup(
            data_dir=data_dir,
            tts="kokoro",
            https_handler=_StubHttpsHandler({kokoro_pack.url: (200, {}, kokoro_tar)}),
        )


def _make_pocket_tar_bz2(root_name: str) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tf:
        files = [
            (f"{root_name}/lm_flow.int8.onnx", b"f"),
            (f"{root_name}/lm_main.int8.onnx", b"m"),
            (f"{root_name}/encoder.int8.onnx", b"e"),
            (f"{root_name}/decoder.int8.onnx", b"d"),
            (f"{root_name}/text_conditioner.int8.onnx", b"t"),
            (f"{root_name}/vocab.json", b"{}"),
            (f"{root_name}/token_scores.json", b"{}"),
        ]
        for name, data in files:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_p0_setup_pocket_skips_espeak_staging_and_path_length_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: setup with tts='pocket' skips ESPEAK_MAX_PATH_LEN check and _stage_espeak_data when requires_espeak=False."""
    # Deep path exceeding ESPEAK_MAX_PATH_LEN (140 chars)
    nested = tmp_path
    while len(str((nested / "espeak-ng-data").resolve())) <= ESPEAK_MAX_PATH_LEN:
        nested = nested / ("p" * 25)
    assert len(str((nested / "espeak-ng-data").resolve())) > ESPEAK_MAX_PATH_LEN

    # Remove espeakng_loader so any attempt to stage espeak would fail
    monkeypatch.setitem(sys.modules, "espeakng_loader", None)  # type: ignore[arg-type]

    pocket_dir_name = "sherpa-onnx-pocket-tts-int8-2026-01-26"
    pocket_url = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{pocket_dir_name}.tar.bz2"
    tar_bytes = _make_pocket_tar_bz2(pocket_dir_name)
    handler = _StubHttpsHandler({pocket_url: (200, {}, tar_bytes)})

    result = run_setup(data_dir=nested, tts="pocket", skip_asr=True, https_handler=handler)
    assert result.tts_pack == "pocket"
    assert result.tts_model_id == pocket_dir_name
    assert result.tts_downloaded is True
    assert result.espeak_staged is False
    assert not espeak_data_dir(nested).exists()
    assert read_config(nested)["default_tts"] == pocket_dir_name
    discovered = discover_tts_model(tts_models_dir(nested) / pocket_dir_name)
    assert discovered.model_type == "pocket"
    assert discovered.supports_cloning is True
