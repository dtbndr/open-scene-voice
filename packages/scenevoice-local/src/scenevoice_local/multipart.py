"""Stdlib-only strict multipart/form-data parser for local HTTP ASR uploads."""

from __future__ import annotations

from dataclasses import dataclass
from email.message import Message
from email.parser import BytesHeaderParser

MAX_MULTIPART_PARTS: int = 64
_MAX_BOUNDARY_LEN: int = 70


class MultipartError(ValueError):
    """Raised when a multipart/form-data payload is malformed (maps to HTTP 400)."""


class MultipartTooLargeError(ValueError):
    """Raised when a decoded multipart file part exceeds the byte cap (maps to HTTP 413)."""


@dataclass(frozen=True)
class MultipartForm:
    """Parsed multipart/form-data files and text fields."""

    files: dict[str, bytes]
    fields: dict[str, list[str]]


def _extract_boundary(content_type: str | None) -> bytes:
    if not content_type or not content_type.strip():
        raise MultipartError("Missing Content-Type header")
    msg = Message()
    msg["Content-Type"] = content_type
    if msg.get_content_type() != "multipart/form-data":
        raise MultipartError("Content-Type must be multipart/form-data")
    boundary = msg.get_param("boundary")
    if not isinstance(boundary, str) or not boundary or len(boundary) > _MAX_BOUNDARY_LEN:
        raise MultipartError("Missing or invalid multipart boundary")
    if not boundary.isascii() or "\r" in boundary or "\n" in boundary:
        raise MultipartError("Invalid multipart boundary characters")
    return boundary.encode("ascii")


def _parse_part_disposition(raw_headers: bytes) -> tuple[str, bool]:
    headers = BytesHeaderParser().parsebytes(raw_headers)
    disp = headers.get("Content-Disposition")
    if not disp:
        raise MultipartError("Multipart part missing Content-Disposition header")
    disp_type = headers.get_content_disposition()
    if disp_type != "form-data":
        raise MultipartError("Multipart Content-Disposition must be form-data")
    name = headers.get_param("name", header="Content-Disposition")
    if not isinstance(name, str) or not name:
        raise MultipartError("Multipart part missing form-data name")
    filename = headers.get_param("filename", header="Content-Disposition")
    is_file = filename is not None or name == "file"
    return name, is_file


def parse_multipart_form(
    content_type: str | None,
    body: bytes,
    *,
    max_file_bytes: int,
) -> MultipartForm:
    """Parse a multipart/form-data body, enforcing part count and decoded file byte caps."""
    boundary = _extract_boundary(content_type)
    delimiter = b"--" + boundary

    if body.startswith(delimiter):
        pos = len(delimiter)
    else:
        first_idx = body.find(b"\r\n" + delimiter)
        if first_idx == -1:
            raise MultipartError("Missing opening multipart boundary")
        pos = first_idx + 2 + len(delimiter)

    files: dict[str, bytes] = {}
    fields: dict[str, list[str]] = {}
    part_count = 0
    closed = False

    while pos <= len(body):
        if body[pos : pos + 2] == b"--":
            closed = True
            break
        if body[pos : pos + 2] != b"\r\n":
            raise MultipartError("Malformed multipart boundary delimiter")
        pos += 2

        next_idx = body.find(b"\r\n" + delimiter, pos)
        if next_idx == -1:
            raise MultipartError("Missing closing multipart boundary")

        part_count += 1
        if part_count > MAX_MULTIPART_PARTS:
            raise MultipartError(f"Multipart request exceeded {MAX_MULTIPART_PARTS} parts")

        part_bytes = body[pos:next_idx]
        pos = next_idx + 2 + len(delimiter)

        sep_idx = part_bytes.find(b"\r\n\r\n")
        if sep_idx == -1:
            raise MultipartError("Malformed multipart part headers")
        raw_headers = part_bytes[:sep_idx]
        part_body = part_bytes[sep_idx + 4 :]

        name, is_file = _parse_part_disposition(raw_headers)
        if is_file:
            if len(part_body) > max_file_bytes:
                raise MultipartTooLargeError(f"Uploaded file exceeded {max_file_bytes} bytes")
            files[name] = part_body
        else:
            try:
                text = part_body.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise MultipartError(f"Invalid UTF-8 in multipart field {name!r}") from exc
            fields.setdefault(name, []).append(text)

    if not closed:
        raise MultipartError("Missing closing multipart boundary")
    return MultipartForm(files=files, fields=fields)
