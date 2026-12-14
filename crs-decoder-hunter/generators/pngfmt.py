import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field

SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_LENGTH = 2**31 - 1

DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
ADAM7 = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)


def chunk(kind: bytes, data: bytes = b"") -> bytes:
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


@dataclass(frozen=True)
class Chunk:
    kind: bytes
    data: bytes
    crc_ok: bool


def iter_chunks(blob: bytes) -> Iterator[Chunk]:
    pos = len(SIGNATURE)
    while pos < len(blob):
        if pos + 12 > len(blob):
            raise ValueError(f"truncated chunk header at offset {pos}")
        (length,) = struct.unpack_from(">I", blob, pos)
        end = pos + 12 + length
        if length > MAX_LENGTH or end > len(blob):
            raise ValueError(f"chunk at offset {pos} runs past the end of the file")
        kind = blob[pos + 4 : pos + 8]
        data = blob[pos + 8 : end - 4]
        (crc,) = struct.unpack_from(">I", blob, end - 4)
        yield Chunk(kind, data, zlib.crc32(kind + data) & 0xFFFFFFFF == crc)
        pos = end


def row_bytes(width: int, depth: int, color_type: int) -> int:
    return (width * depth * CHANNELS[color_type] + 7) // 8


def pass_sizes(width: int, height: int, interlace: int) -> list[tuple[int, int]]:
    if not interlace:
        return [(width, height)]
    sizes = []
    for x0, y0, dx, dy in ADAM7:
        w = (width - x0 + dx - 1) // dx if width > x0 else 0
        h = (height - y0 + dy - 1) // dy if height > y0 else 0
        if w and h:
            sizes.append((w, h))
    return sizes


def raw_size(width: int, height: int, depth: int, color_type: int, interlace: int) -> int:
    return sum(h * (1 + row_bytes(w, depth, color_type)) for w, h in pass_sizes(width, height, interlace))


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def validate(blob: bytes) -> Report:
    report = Report()
    problems = report.problems
    if not blob.startswith(SIGNATURE):
        problems.append("missing PNG signature")
        return report
    try:
        chunks = list(iter_chunks(blob))
    except ValueError as exc:
        problems.append(str(exc))
        return report

    if not chunks or chunks[0].kind != b"IHDR" or len(chunks[0].data) != 13:
        problems.append("first chunk is not a 13 byte IHDR")
        return report

    width, height, depth, color_type, compression, filtering, interlace = struct.unpack(
        ">IIBBBBB", chunks[0].data
    )
    if not (0 < width <= MAX_LENGTH and 0 < height <= MAX_LENGTH):
        problems.append(f"image size {width}x{height} is out of range")
    if depth not in DEPTHS.get(color_type, ()):
        problems.append(f"bit depth {depth} is not allowed for color type {color_type}")
    if compression or filtering or interlace > 1:
        problems.append("unknown compression, filter or interlace method")

    kinds = [c.kind for c in chunks]
    if kinds[-1] != b"IEND":
        problems.append("last chunk is not IEND")
    if kinds.count(b"IHDR") > 1:
        problems.append("more than one IHDR")
    bad_crc = sorted({c.kind.decode("latin-1") for c in chunks if not c.crc_ok})
    if bad_crc:
        problems.append(f"bad CRC in {', '.join(bad_crc)}")

    idat = [i for i, k in enumerate(kinds) if k == b"IDAT"]
    if not idat:
        problems.append("no IDAT chunk")
        return report
    if idat != list(range(idat[0], idat[-1] + 1)):
        problems.append("IDAT chunks are not consecutive")
    if b"PLTE" in kinds:
        if color_type in (0, 4):
            problems.append(f"PLTE is not allowed for color type {color_type}")
        if kinds.index(b"PLTE") > idat[0]:
            problems.append("PLTE comes after IDAT")
    elif color_type == 3:
        problems.append("palette image has no PLTE")

    if depth not in DEPTHS.get(color_type, ()):
        return report
    expected = raw_size(width, height, depth, color_type, interlace)
    stream = b"".join(chunks[i].data for i in idat)
    inflater = zlib.decompressobj()
    try:
        data = inflater.decompress(stream, expected + 1)
    except zlib.error as exc:
        problems.append(f"IDAT stream does not inflate: {exc}")
        return report
    if len(data) < expected:
        problems.append(f"IDAT holds {len(data)} of {expected} image bytes")
    elif len(data) == expected and not inflater.eof:
        problems.append("IDAT stream is cut short")
    return report
