"""Tests for the tag of H.265 video that Apple's player needs."""

import struct

import av
import pytest

from soundtrackid.hevc_tag import use_hvc1
from tests.media import FPS, write_video


@pytest.fixture
def film(tmp_path):
    """An MP4 with H.265 video tagged hev1, as FFmpeg writes it."""
    return write_video(tmp_path / "film.mp4", seconds=1, codec="libx265")


def _tag(path):
    with av.open(str(path)) as container:
        return container.streams.video[0].codec_context.codec_tag


def _frames(path):
    with av.open(str(path)) as container:
        return [f.to_ndarray().tobytes() for f in container.decode(video=0)]


def _parameter_sets(data):
    """The type of each array of parameter sets, and whether it is complete."""
    at = data.index(b"hvcC") + 4 + 22
    count, at = data[at], at + 1
    arrays = {}
    for _ in range(count):
        head, units = struct.unpack_from(">BH", data, at)
        arrays[head & 0x3F] = bool(head & 0x80)
        at += 3
        for _ in range(units):
            at += 2 + struct.unpack_from(">H", data, at)[0]
    return arrays


def test_hev1_becomes_hvc1_and_the_video_stays_the_same(film):
    before, frames = film.read_bytes(), _frames(film)
    assert _tag(film) == "hev1" and len(frames) == FPS

    use_hvc1(film)

    after = film.read_bytes()
    assert _tag(film) == "hvc1"
    assert _frames(film) == frames
    # Only the tag (two letters of it) and the flags of the three sets differ.
    assert len(after) == len(before)
    assert sum(a != b for a, b in zip(after, before)) == 5
    sets = _parameter_sets(after)
    assert sets[32] and sets[33] and sets[34]


def test_the_video_data_may_have_a_64_bit_size(film):
    """As in a film over 4 GB, with the track's description after it."""
    data = film.read_bytes()
    at = data.index(b"mdat") - 4
    assert data[at - 8 : at] == b"\0\0\0\x08free"  # room FFmpeg leaves for it
    size = int.from_bytes(data[at : at + 4])
    large = struct.pack(">I4sQ", 1, b"mdat", size + 8)
    film.write_bytes(data[: at - 8] + large + data[at + 8 :])
    frames = _frames(film)

    use_hvc1(film)

    assert _tag(film) == "hvc1"
    assert _frames(film) == frames


def test_parameter_sets_missing_from_the_header_keep_hev1(film):
    """They are between the frames then, which hvc1 rules out."""
    data = bytearray(film.read_bytes())
    data[data.index(b"hvcC") + 4 + 22] = 0  # no arrays
    film.write_bytes(data)

    use_hvc1(film)

    assert film.read_bytes() == data


@pytest.mark.parametrize("what", ["hvc1", "mpeg4", "mkv", "broken", "empty"])
def test_other_files_stay_as_they_are(tmp_path, film, what):
    path = tmp_path / "other.mp4"
    if what == "hvc1":
        use_hvc1(film)
        path = film
    elif what == "mpeg4":
        write_video(path, seconds=1)
    elif what == "mkv":
        path = write_video(tmp_path / "other.mkv", seconds=1, codec="libx265")
    elif what == "broken":
        path.write_bytes(film.read_bytes()[:-400])  # cut within the description
    else:
        path.write_bytes(b"")
    before, changed = path.read_bytes(), path.stat().st_mtime_ns

    use_hvc1(path)

    assert path.read_bytes() == before
    assert path.stat().st_mtime_ns == changed


def test_a_file_that_cannot_be_changed_is_left(film):
    """The analysis and the player go on without the change."""
    before = film.read_bytes()
    film.chmod(0o444)

    use_hvc1(film)

    film.chmod(0o644)
    assert film.read_bytes() == before


def test_a_missing_file_is_no_error(tmp_path):
    use_hvc1(tmp_path / "gone.mp4")
