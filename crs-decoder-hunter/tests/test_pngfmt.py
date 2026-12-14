import struct
import zlib

import pytest

from generators.pngfmt import SIGNATURE, chunk, iter_chunks, raw_size, validate


def tiny_png(*extra: bytes, idat: bytes | None = None) -> bytes:
    header = chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0))
    data = idat if idat is not None else zlib.compress(b"\x00\x10\x20\x00\x30\x40")
    return SIGNATURE + header + b"".join(extra) + chunk(b"IDAT", data) + chunk(b"IEND")


def test_chunk_has_length_and_crc():
    raw = chunk(b"tEXt", b"Title\x00hi")
    assert raw[:4] == struct.pack(">I", 8)
    assert raw[-4:] == struct.pack(">I", zlib.crc32(b"tEXtTitle\x00hi"))
    (parsed,) = iter_chunks(SIGNATURE + raw)
    assert parsed.kind == b"tEXt" and parsed.crc_ok


def test_iter_chunks_rejects_truncated_input():
    with pytest.raises(ValueError):
        list(iter_chunks(tiny_png()[:-6]))


def test_raw_size_counts_filter_bytes_and_passes():
    assert raw_size(2, 2, 8, 0, 0) == 6
    assert raw_size(8, 8, 8, 2, 1) > raw_size(8, 8, 8, 2, 0)


def test_minimal_file_is_valid():
    report = validate(tiny_png())
    assert report.ok, report.problems


@pytest.mark.parametrize(
    "blob, problem",
    [
        (b"\x89PNG\r\n\x1a\x00" + tiny_png()[8:], "signature"),
        (tiny_png()[:-12], "IEND"),
        (tiny_png(idat=zlib.compress(b"\x00\x10")), "2 of 6 image bytes"),
        (tiny_png(idat=zlib.compress(bytes(6))[:-3]), "cut short"),
        (tiny_png(chunk(b"PLTE", bytes(6))), "PLTE"),
    ],
)
def test_structural_problems_are_reported(blob, problem):
    report = validate(blob)
    assert not report.ok
    assert any(problem in p for p in report.problems), report.problems


def test_bad_crc_is_reported():
    blob = bytearray(tiny_png())
    blob[-20] ^= 0xFF
    assert any("CRC" in p for p in validate(bytes(blob)).problems)
