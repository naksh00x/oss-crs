import random
import struct
import zlib
from dataclasses import dataclass, field

from .pngfmt import CHANNELS, DEPTHS, SIGNATURE, chunk, pass_sizes, row_bytes

WIDTHS = (1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 64, 65, 127)
TEXT_KEYWORDS = ("Title", "Author", "Description", "Comment", "Software", "Source", "Warning")
D50 = (0x0000F6D6, 0x00010000, 0x0000D32D)


@dataclass
class Image:
    width: int
    height: int
    depth: int
    color_type: int
    interlace: int
    palette_size: int = 0
    before_plte: list[bytes] = field(default_factory=list)
    plte: list[bytes] = field(default_factory=list)
    before_idat: list[bytes] = field(default_factory=list)
    idat: list[bytes] = field(default_factory=list)
    after_idat: list[bytes] = field(default_factory=list)

    def encode(self) -> bytes:
        header = struct.pack(
            ">IIBBBBB", self.width, self.height, self.depth, self.color_type, 0, 0, self.interlace
        )
        parts = [chunk(b"IHDR", header), *self.before_plte, *self.plte, *self.before_idat, *self.idat]
        return SIGNATURE + b"".join([*parts, *self.after_idat, chunk(b"IEND")])


def _ascii(rng: random.Random, low: int, high: int) -> bytes:
    return bytes(rng.randrange(32, 127) for _ in range(rng.randint(low, high)))


def _keyword(rng: random.Random) -> bytes:
    if rng.random() < 0.7:
        return rng.choice(TEXT_KEYWORDS).encode()
    return _ascii(rng, 1, 79).strip() or b"k"


def _sample_depth(image: Image) -> int:
    return 8 if image.color_type == 3 else image.depth


def _icc_profile(rng: random.Random, gray: bool) -> bytes:
    tags = [b"wtpt", b"kTRC"] if gray else [b"wtpt", b"rXYZ", b"gXYZ", b"bXYZ", b"rTRC", b"gTRC", b"bTRC"]
    xyz = b"XYZ " + bytes(4) + struct.pack(">3I", *D50)
    curve = (
        b"curv" + bytes(4) + struct.pack(">I", 1) + struct.pack(">H", rng.choice((0x0100, 0x0233, 0x01CD)))
    )
    curve += bytes(-len(curve) % 4)
    table_end = 128 + 4 + 12 * len(tags)
    entries, body, offset = [], b"", table_end
    for tag in tags:
        data = curve if tag.endswith(b"TRC") else xyz
        entries.append(struct.pack(">4sII", tag, offset, len(data)))
        body += data
        offset += len(data)
    size = offset
    header = struct.pack(
        ">I4sI4s4s4s12s4s4sI4s4s8sI12s",
        size,
        b"lcms",
        rng.choice((0x02100000, 0x04300000)),
        b"mntr",
        b"GRAY" if gray else b"RGB ",
        b"XYZ ",
        bytes(12),
        b"acsp",
        b"APPL",
        0,
        bytes(4),
        bytes(4),
        bytes(8),
        rng.randrange(4),
        struct.pack(">3I", *D50),
    )
    header += bytes(128 - len(header))
    return header + struct.pack(">I", len(tags)) + b"".join(entries) + body


def _color_chunks(rng: random.Random, image: Image) -> None:
    out = image.before_plte
    if rng.random() < 0.4:
        out.append(chunk(b"gAMA", struct.pack(">I", rng.choice((45455, 100000, 50000, 220000)))))
    if rng.random() < 0.35:
        out.append(chunk(b"cHRM", struct.pack(">8I", 31270, 32900, 64000, 33000, 30000, 60000, 15000, 6000)))
    if rng.random() < 0.25:
        out.append(chunk(b"sRGB", bytes([rng.randrange(4)])))
    elif rng.random() < 0.3:
        gray = image.color_type in (0, 4)
        profile = zlib.compress(_icc_profile(rng, gray))
        out.append(chunk(b"iCCP", _keyword(rng) + b"\x00\x00" + profile))
    if rng.random() < 0.35:
        count = 3 if image.color_type in (2, 3) else CHANNELS[image.color_type]
        out.append(chunk(b"sBIT", bytes(rng.randint(1, _sample_depth(image)) for _ in range(count))))
    if rng.random() < 0.15:
        out.append(
            chunk(b"cICP", bytes([rng.choice((1, 9, 12)), rng.choice((1, 13, 16, 18)), 0, rng.randrange(2)]))
        )
    if rng.random() < 0.15:
        primaries = (35400, 14600, 8500, 39850, 6550, 2300, 15635, 16450)
        out.append(chunk(b"mDCV", struct.pack(">8H2I", *primaries, 10000000, 1)))
    if rng.random() < 0.15:
        out.append(chunk(b"cLLI", struct.pack(">2I", rng.randrange(1, 10**7), rng.randrange(1, 10**7))))


def _palette(rng: random.Random, image: Image) -> None:
    if image.color_type == 3:
        image.palette_size = rng.randint(1, 2**image.depth)
    elif image.color_type in (2, 6) and rng.random() < 0.2:
        image.palette_size = rng.randint(1, 256)
    if image.palette_size:
        image.plte.append(chunk(b"PLTE", rng.randbytes(3 * image.palette_size)))


def _transparency_and_background(rng: random.Random, image: Image) -> None:
    out = image.before_idat
    ct, top = image.color_type, (1 << _sample_depth(image)) - 1
    if rng.random() < 0.5:
        if ct == 0:
            out.append(chunk(b"tRNS", struct.pack(">H", rng.randint(0, top))))
        elif ct == 2:
            out.append(chunk(b"tRNS", struct.pack(">3H", *(rng.randint(0, top) for _ in range(3)))))
        elif ct == 3:
            out.append(chunk(b"tRNS", rng.randbytes(rng.randint(1, image.palette_size))))
    if rng.random() < 0.4:
        if ct == 3:
            out.append(chunk(b"bKGD", bytes([rng.randrange(image.palette_size)])))
        elif ct in (0, 4):
            out.append(chunk(b"bKGD", struct.pack(">H", rng.randint(0, top))))
        else:
            out.append(chunk(b"bKGD", struct.pack(">3H", *(rng.randint(0, top) for _ in range(3)))))
    if ct == 3 and rng.random() < 0.3:
        out.append(
            chunk(
                b"hIST",
                struct.pack(f">{image.palette_size}H", *rng.choices(range(65536), k=image.palette_size)),
            )
        )


def _float(rng: random.Random) -> bytes:
    return rng.choice(
        (f"{rng.uniform(0.001, 1000):.4f}", f"{rng.uniform(1, 9):.3f}e{rng.randint(-5, 5)}", "1")
    ).encode()


def _metadata_chunks(rng: random.Random, image: Image) -> None:
    out = image.before_idat
    if rng.random() < 0.3:
        out.append(
            chunk(
                b"pHYs", struct.pack(">IIB", rng.randint(1, 20000), rng.randint(1, 20000), rng.randrange(2))
            )
        )
    if rng.random() < 0.2:
        out.append(
            chunk(
                b"oFFs",
                struct.pack(">iiB", rng.randint(-5000, 5000), rng.randint(-5000, 5000), rng.randrange(2)),
            )
        )
    if rng.random() < 0.2:
        unit = rng.choice((1, 2))
        out.append(chunk(b"sCAL", bytes([unit]) + _float(rng) + b"\x00" + _float(rng)))
    if rng.random() < 0.15:
        equation = rng.randrange(4)
        params = [_float(rng) for _ in range((2, 3, 3, 4)[equation])]
        body = _keyword(rng) + b"\x00" + struct.pack(">iiBB", 0, rng.randint(1, 65535), equation, len(params))
        out.append(chunk(b"pCAL", body + _ascii(rng, 0, 8) + b"\x00" + b"\x00".join(params)))
    if rng.random() < 0.2:
        depth = rng.choice((8, 16))
        entry = 6 if depth == 8 else 10
        entries = rng.randbytes(entry * rng.randint(0, 12))
        out.append(chunk(b"sPLT", _keyword(rng) + b"\x00" + bytes([depth]) + entries))
    if rng.random() < 0.2:
        order = rng.choice((b"MM\x00*", b"II*\x00"))
        out.append(chunk(b"eXIf", order + rng.randbytes(rng.randint(4, 64))))


def _text_chunk(rng: random.Random) -> bytes:
    kind = rng.choice((b"tEXt", b"zTXt", b"iTXt"))
    keyword, text = _keyword(rng), _ascii(rng, 0, 200)
    if kind == b"tEXt":
        return chunk(kind, keyword + b"\x00" + text)
    if kind == b"zTXt":
        return chunk(kind, keyword + b"\x00\x00" + zlib.compress(text))
    compressed = rng.random() < 0.5
    body = zlib.compress(text) if compressed else text
    lang = rng.choice((b"", b"en", b"en-us", b"x-klingon"))
    return chunk(
        kind,
        keyword + b"\x00" + bytes([compressed, 0]) + lang + b"\x00" + _ascii(rng, 0, 20) + b"\x00" + body,
    )


def _late_chunks(rng: random.Random, image: Image) -> None:
    for target in (image.before_idat, image.after_idat):
        for _ in range(rng.choice((0, 0, 1, 2, 3))):
            target.append(_text_chunk(rng))
    if rng.random() < 0.25:
        stamp = struct.pack(
            ">HBBBBB",
            rng.randint(1990, 2030),
            rng.randint(1, 12),
            rng.randint(1, 31),
            rng.randrange(24),
            rng.randrange(60),
            rng.randrange(61),
        )
        rng.choice((image.before_idat, image.after_idat)).append(chunk(b"tIME", stamp))
    if rng.random() < 0.15:
        image.after_idat.append(
            chunk(rng.choice((b"prVt", b"vpAg", b"zzZz")), rng.randbytes(rng.randint(0, 32)))
        )


def _pixels(rng: random.Random, image: Image) -> bytes:
    rows = []
    for width, height in pass_sizes(image.width, image.height, image.interlace):
        size = row_bytes(width, image.depth, image.color_type)
        for _ in range(height):
            if image.color_type == 3 and image.depth == 8:
                row = bytes(rng.randrange(image.palette_size) for _ in range(size))
            elif rng.random() < 0.5:
                row = rng.randbytes(size)
            else:
                start, step = rng.randrange(256), rng.randrange(1, 9)
                row = bytes((start + i * step) & 0xFF for i in range(size))
            rows.append(bytes([rng.randrange(5)]) + row)
    return b"".join(rows)


def _image_data(rng: random.Random, image: Image) -> None:
    stream = zlib.compress(_pixels(rng, image), rng.choice((0, 1, 6, 9)))
    cuts = sorted(rng.sample(range(1, len(stream)), k=min(rng.randrange(4), len(stream) - 1)))
    pieces = [stream[a:b] for a, b in zip([0, *cuts], [*cuts, len(stream)], strict=True)]
    if rng.random() < 0.1:
        pieces.insert(0, b"")
    image.idat = [chunk(b"IDAT", piece) for piece in pieces]


def _short_palette(rng: random.Random, image: Image) -> bool:
    if image.color_type != 3 or image.palette_size < 2:
        return False
    image.plte = [chunk(b"PLTE", rng.randbytes(3 * rng.randint(1, image.palette_size - 1)))]
    return True


def _long_trns(rng: random.Random, image: Image) -> bool:
    if image.color_type != 3:
        return False
    image.before_idat.append(chunk(b"tRNS", rng.randbytes(image.palette_size + rng.randint(1, 8))))
    return True


def _bad_sbit(rng: random.Random, image: Image) -> bool:
    count = 3 if image.color_type in (2, 3) else CHANNELS[image.color_type]
    values = [rng.choice((0, _sample_depth(image) + 1, 255)) for _ in range(count)]
    image.before_plte.append(chunk(b"sBIT", bytes(values)))
    return True


def _cut_stream(rng: random.Random, image: Image) -> bool:
    last = image.idat[-1]
    data = last[8:-4]
    if len(data) < 2:
        return False
    image.idat[-1] = chunk(b"IDAT", data[: rng.randrange(1, len(data))])
    return True


def _zero_gamma(rng: random.Random, image: Image) -> bool:
    image.before_plte.append(chunk(b"gAMA", struct.pack(">I", 0)))
    return True


def _bad_hist(rng: random.Random, image: Image) -> bool:
    if image.color_type != 3:
        return False
    image.before_idat.append(chunk(b"hIST", rng.randbytes(2 * image.palette_size + 2)))
    return True


def _broken_icc(rng: random.Random, image: Image) -> bool:
    profile = bytearray(_icc_profile(rng, image.color_type in (0, 4)))
    struct.pack_into(">I", profile, 128 + 4 + 4, len(profile) + rng.randint(1, 512))
    image.before_plte.append(chunk(b"iCCP", b"icc\x00\x00" + zlib.compress(bytes(profile))))
    return True


def _late_plte(rng: random.Random, image: Image) -> bool:
    if image.color_type not in (2, 6):
        return False
    image.after_idat.insert(0, chunk(b"PLTE", rng.randbytes(3 * rng.randint(1, 256))))
    return True


FAULTS = (_short_palette, _long_trns, _bad_sbit, _cut_stream, _zero_gamma, _bad_hist, _broken_icc, _late_plte)


def generate(rng: random.Random, fault_rate: float = 0.2) -> bytes:
    color_type = rng.choice(tuple(DEPTHS))
    image = Image(
        width=rng.choice(WIDTHS),
        height=rng.randint(1, 24),
        depth=rng.choice(DEPTHS[color_type]),
        color_type=color_type,
        interlace=int(rng.random() < 0.35),
    )
    _color_chunks(rng, image)
    _palette(rng, image)
    _transparency_and_background(rng, image)
    _metadata_chunks(rng, image)
    _late_chunks(rng, image)
    _image_data(rng, image)
    if rng.random() < fault_rate:
        for fault in rng.sample(FAULTS, k=len(FAULTS)):
            if fault(rng, image):
                break
    return image.encode()
