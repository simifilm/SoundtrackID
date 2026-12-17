"""The tag of H.265 video in an MP4 or MOV.

Such video is tagged hev1 or hvc1. FFmpeg writes hev1 unless told otherwise, but
Apple's player, the app's on a Mac, shows only hvc1: a film tagged hev1 stays
black there. The video itself is the same; the two differ in where the parameter
sets a decoder starts from may be: for hvc1 all in the file's header, for hev1
also between the frames.
"""

import logging
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

log = logging.getLogger(__name__)

# The boxes around the parameter sets (hvcC) of a video tagged hev1, each with
# the size of its own fields, which come before the boxes in it.
_AROUND = {
    b"moov": 0,
    b"trak": 0,
    b"mdia": 0,
    b"minf": 0,
    b"stbl": 0,
    b"stsd": 8,
    b"hev1": 78,
}
_PARAMETER_SETS = {32, 33, 34}  # VPS, SPS and PPS, which a decoder needs
_COMPLETE = 0x80  # flag of a type's sets: none of them are between the frames


def use_hvc1(path: Path) -> None:
    """Tag the file's H.265 video hvc1 if it is hev1, in place, as FFmpeg's
    `-c copy -tag:v hvc1` does in a copy. Only if the header has the parameter
    sets; any other file stays as it is. Best-effort: never raises."""
    try:
        with path.open("rb") as f:
            changes = _changes(f, 0, path.stat().st_size)
        if changes:
            with path.open("r+b") as f:
                for at, data in changes:
                    f.seek(at)
                    f.write(data)
            log.info("Tagged the H.265 video of %s hvc1 instead of hev1", path)
    except Exception:
        log.warning("Could not check the video's tag: %s", path, exc_info=True)


def _changes(f: BinaryIO, start: int, end: int) -> list[tuple[int, bytes]]:
    """What to write where, for the boxes from `start` to `end`. The tag comes
    after its flags, so a change cut short is done again the next time."""
    changes = []
    for kind, at, content, box_end in _boxes(f, start, end):
        if kind == b"hvcC":
            f.seek(content)
            changes += _complete(f.read(box_end - content), content)
        elif kind in _AROUND:
            inside = _changes(f, content + _AROUND[kind], box_end)
            if kind == b"hev1" and inside:
                inside.append((at, b"hvc1"))
            changes += inside
    return changes


def _boxes(f: BinaryIO, start: int, end: int) -> Iterator[tuple[bytes, int, int, int]]:
    """(type, where its type is, where its content starts, where it ends) of
    each box from `start` to `end`, up to one that doesn't fit."""
    while start + 8 <= end:
        f.seek(start)
        size, kind = struct.unpack(">I4s", f.read(8))
        content = start + 8
        if size == 1:  # too large for 32 bits: in the 64 after the type
            size = int.from_bytes(f.read(8))
            content += 8
        elif size == 0:  # up to the end
            size = end - start
        if start + size < content or start + size > end:
            return
        yield kind, start + 4, content, start + size
        start += size


def _complete(hvcc: bytes, at: int) -> list[tuple[int, bytes]]:
    """Flag the parameter sets of `hvcc`, the content of the hvcC box at `at`,
    as complete, as hvc1 demands; [] when one is missing."""
    flags = {}
    pos = 23
    for _ in range(hvcc[22]):
        head, units = struct.unpack_from(">BH", hvcc, pos)
        if head & 0x3F in _PARAMETER_SETS:
            flags[head & 0x3F] = (at + pos, bytes([head | _COMPLETE]))
        pos += 3
        for _ in range(units):
            pos += 2 + struct.unpack_from(">H", hvcc, pos)[0]
    return list(flags.values()) if flags.keys() == _PARAMETER_SETS else []
