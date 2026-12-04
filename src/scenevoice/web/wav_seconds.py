import os
import struct
from pathlib import Path

from .hash_wav import AUDIO_CAP
from .open_regular_file import open_regular_file
from .workspace_error import FileTooLargeError

HEADER_BYTES = 4096


def parse_wav_seconds(head: bytes, size: int) -> float | None:
    """The playing time of a PCM WAV from its header: the `data` chunk length over the `fmt ` byte rate.

    `head` is the start of the file and `size` its full length: a `data` length that is missing, streamed (0xFFFFFFFF) or
    longer than the file is read as "to the end of the file". None for anything that is not a WAV with both chunks.
    """
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        return None
    byte_rate = 0
    position = 12
    while position + 8 <= len(head):
        chunk_id = head[position : position + 4]
        (chunk_size,) = struct.unpack_from("<I", head, position + 4)
        body = position + 8
        if chunk_id == b"fmt " and chunk_size >= 16 and body + 12 <= len(head):
            (byte_rate,) = struct.unpack_from("<I", head, body + 8)
        elif chunk_id == b"data":
            if byte_rate <= 0:
                return None
            return min(chunk_size, max(size - body, 0)) / byte_rate
        position = body + chunk_size + (chunk_size & 1)
    return None


def wav_seconds(path: Path, key_file: Path | None) -> float | None:
    """Seconds of audio in a plain WAV, read from its header only; None when refused or unreadable."""
    try:
        opened = open_regular_file(path, AUDIO_CAP, key_file)
    except FileTooLargeError:
        return None
    if opened is None:
        return None
    fd, size = opened
    try:
        head = os.read(fd, HEADER_BYTES)
    except OSError:
        return None
    finally:
        os.close(fd)
    return parse_wav_seconds(head, size)
