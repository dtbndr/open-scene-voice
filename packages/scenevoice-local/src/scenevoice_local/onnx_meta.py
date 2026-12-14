"""Pure-Python protobuf wire-format reader for ONNX ModelProto.metadata_props."""

from __future__ import annotations

import os
from pathlib import Path
from typing import BinaryIO

MAX_METADATA_BYTES: int = 1024 * 1024  # 1 MiB cap on total field-14 bytes read
_METADATA_PROPS_FIELD: int = 14
_MAX_VARINT_BYTES: int = 10


class OnnxMetadataError(ValueError):
    """Raised when an ONNX file has malformed, truncated, or oversized metadata."""


def _read_varint_stream(stream: BinaryIO) -> int | None:
    """Read a protobuf varint from stream; returns None on clean EOF at byte 0."""
    result = 0
    shift = 0
    for idx in range(_MAX_VARINT_BYTES):
        raw = stream.read(1)
        if not raw:
            if idx == 0:
                return None
            raise OnnxMetadataError("Unexpected EOF while reading protobuf varint")
        byte = raw[0]
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result
        shift += 7
    raise OnnxMetadataError("Protobuf varint exceeds 10 bytes")


def _read_varint_bytes(buf: bytes, pos: int) -> tuple[int, int]:
    """Read a protobuf varint from an in-memory buffer starting at pos."""
    result = 0
    shift = 0
    end = len(buf)
    for _ in range(_MAX_VARINT_BYTES):
        if pos >= end:
            raise OnnxMetadataError("Unexpected EOF inside StringStringEntryProto varint")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
    raise OnnxMetadataError("Protobuf varint inside entry exceeds 10 bytes")


def _parse_string_string_entry(buf: bytes) -> tuple[str, str]:
    """Decode an ONNX StringStringEntryProto (field 1=key, field 2=value)."""
    key = ""
    value = ""
    pos = 0
    end = len(buf)
    while pos < end:
        tag, pos = _read_varint_bytes(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            _, pos = _read_varint_bytes(buf, pos)
        elif wire_type == 1:
            pos += 8
            if pos > end:
                raise OnnxMetadataError("Truncated 64-bit field inside metadata entry")
        elif wire_type == 2:
            length, pos = _read_varint_bytes(buf, pos)
            if pos + length > end:
                raise OnnxMetadataError("Truncated length-delimited field inside metadata entry")
            raw = buf[pos : pos + length]
            pos += length
            if field_num == 1:
                try:
                    key = raw.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise OnnxMetadataError("Invalid UTF-8 in metadata key") from exc
            elif field_num == 2:
                try:
                    value = raw.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise OnnxMetadataError("Invalid UTF-8 in metadata value") from exc
        elif wire_type == 5:
            pos += 4
            if pos > end:
                raise OnnxMetadataError("Truncated 32-bit field inside metadata entry")
        else:
            raise OnnxMetadataError(f"Unsupported protobuf wire type {wire_type} in metadata entry")
    return key, value


def _checked_seek(stream: BinaryIO, target: int, file_size: int) -> None:
    if target < 0 or target > file_size:
        raise OnnxMetadataError(
            f"Malformed ONNX protobuf: seek target {target} exceeds file size {file_size}"
        )
    stream.seek(target)


def read_onnx_metadata(path: Path) -> dict[str, str]:
    """Read ONNX ModelProto.metadata_props (field 14) while seek-skipping graph weights."""
    metadata: dict[str, str] = {}
    total_meta_bytes = 0

    with open(path, "rb") as stream:
        file_size = os.fstat(stream.fileno()).st_size
        while True:
            tag = _read_varint_stream(stream)
            if tag is None:
                break
            field_num = tag >> 3
            wire_type = tag & 0x07
            if field_num == 0:
                raise OnnxMetadataError("Invalid protobuf field number 0")

            if wire_type == 0:
                val = _read_varint_stream(stream)
                if val is None:
                    raise OnnxMetadataError("Unexpected EOF reading varint field value")
            elif wire_type == 1:
                _checked_seek(stream, stream.tell() + 8, file_size)
            elif wire_type == 2:
                length = _read_varint_stream(stream)
                if length is None:
                    raise OnnxMetadataError("Unexpected EOF reading length-delimited size")
                pos = stream.tell()
                if length < 0 or pos + length > file_size:
                    raise OnnxMetadataError(
                        f"Malformed ONNX protobuf: field {field_num} length {length} exceeds EOF"
                    )
                if field_num == _METADATA_PROPS_FIELD:
                    total_meta_bytes += length
                    if total_meta_bytes > MAX_METADATA_BYTES:
                        raise OnnxMetadataError(
                            f"ONNX metadata_props exceeds {MAX_METADATA_BYTES} byte limit"
                        )
                    payload = stream.read(length)
                    if len(payload) != length:
                        raise OnnxMetadataError("Short read while reading ONNX metadata_props")
                    key, value = _parse_string_string_entry(payload)
                    metadata[key] = value
                else:
                    _checked_seek(stream, pos + length, file_size)
            elif wire_type == 5:
                _checked_seek(stream, stream.tell() + 4, file_size)
            else:
                raise OnnxMetadataError(f"Unsupported protobuf wire type {wire_type}")

    return metadata
