import ctypes
import errno
import os
import sys
from pathlib import Path
from typing import Any

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_FILE_SHARE_DELETE = 0x00000004
_CREATE_NEW = 1
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_NORMAL = 0x00000080
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_ERROR_FILE_EXISTS = 80
_ERROR_ALREADY_EXISTS = 183
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", ctypes.c_uint32),
        ("ftCreationTime", _FILETIME),
        ("ftLastAccessTime", _FILETIME),
        ("ftLastWriteTime", _FILETIME),
        ("dwVolumeSerialNumber", ctypes.c_uint32),
        ("nFileSizeHigh", ctypes.c_uint32),
        ("nFileSizeLow", ctypes.c_uint32),
        ("nNumberOfLinks", ctypes.c_uint32),
        ("nFileIndexHigh", ctypes.c_uint32),
        ("nFileIndexLow", ctypes.c_uint32),
    ]


def _kernel32() -> Any:
    if sys.platform != "win32":
        raise OSError("Windows file open helper is only supported on win32")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.GetFileInformationByHandle.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION),
    ]
    kernel32.GetFileInformationByHandle.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    return kernel32


def _win_open_handle(path: str | Path, *, access: int, share: int, disposition: int, flags: int) -> int:
    if sys.platform != "win32":
        raise OSError("Windows file open helper is only supported on win32")
    kernel32 = _kernel32()
    handle = kernel32.CreateFileW(str(path), access, share, None, disposition, flags, None)
    if not handle or handle == _INVALID_HANDLE_VALUE:
        winerr = ctypes.get_last_error()
        if disposition == _CREATE_NEW and winerr in (_ERROR_FILE_EXISTS, _ERROR_ALREADY_EXISTS):
            raise FileExistsError(errno.EEXIST, "File exists", str(path))
        raise ctypes.WinError(winerr)

    info = _BY_HANDLE_FILE_INFORMATION()
    if not kernel32.GetFileInformationByHandle(ctypes.c_void_p(handle), ctypes.byref(info)):
        err = ctypes.WinError(ctypes.get_last_error())
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        raise err
    if info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        raise OSError(errno.ELOOP, "Reparse point refused", str(path))
    return int(handle)


def win_open_readonly(path: str | Path) -> int:
    """Open an existing regular file read-only on Windows without following reparse points, returning a binary fd."""
    if sys.platform != "win32":
        raise OSError("win_open_readonly is only supported on win32")
    import msvcrt

    handle = _win_open_handle(
        path,
        access=_GENERIC_READ,
        share=_FILE_SHARE_READ | _FILE_SHARE_WRITE | _FILE_SHARE_DELETE,
        disposition=_OPEN_EXISTING,
        flags=_FILE_FLAG_OPEN_REPARSE_POINT,
    )
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        _kernel32().CloseHandle(ctypes.c_void_p(handle))
        raise


def win_create_exclusive(path: str | Path) -> int:
    """Create a new file exclusively on Windows without following reparse points, returning a binary write fd."""
    if sys.platform != "win32":
        raise OSError("win_create_exclusive is only supported on win32")
    import msvcrt

    handle = _win_open_handle(
        path,
        access=_GENERIC_WRITE,
        share=_FILE_SHARE_READ,
        disposition=_CREATE_NEW,
        flags=_FILE_ATTRIBUTE_NORMAL | _FILE_FLAG_OPEN_REPARSE_POINT,
    )
    try:
        return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
    except OSError:
        _kernel32().CloseHandle(ctypes.c_void_p(handle))
        raise


def win_final_path_by_handle(fd: int) -> Path:
    """Return the canonical Win32 path for an open file descriptor via GetFinalPathNameByHandleW."""
    if sys.platform != "win32":
        raise OSError("win_final_path_by_handle is only supported on win32")
    import msvcrt

    handle = msvcrt.get_osfhandle(fd)
    kernel32 = _kernel32()
    kernel32.GetFinalPathNameByHandleW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
    ]
    kernel32.GetFinalPathNameByHandleW.restype = ctypes.c_uint32
    size = 1024
    while True:
        buf = ctypes.create_unicode_buffer(size)
        got = kernel32.GetFinalPathNameByHandleW(ctypes.c_void_p(handle), buf, size, 0)
        if got == 0:
            raise ctypes.WinError(ctypes.get_last_error())
        if got < size:
            raw = buf.value
            if raw.startswith("\\\\?\\UNC\\"):
                raw = "\\\\" + raw[8:]
            elif raw.startswith("\\\\?\\"):
                raw = raw[4:]
            return Path(raw)
        size = got + 1


def win_is_reparse_point(path: str | Path) -> bool:
    """True when `path` exists on Windows and carries FILE_ATTRIBUTE_REPARSE_POINT."""
    if sys.platform != "win32":
        return False
    kernel32 = _kernel32()
    kernel32.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
    kernel32.GetFileAttributesW.restype = ctypes.c_uint32
    attrs = kernel32.GetFileAttributesW(str(path))
    if attrs == 0xFFFFFFFF:
        return False
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)
