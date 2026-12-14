You are writing a seed generator for fuzzing a PNG decoder (libpng, read side).

The fuzzer already has a corpus. Your job is to produce PNG files that reach parts of the
decoder the current corpus does not. Random bytes are useless here: libpng rejects a file
as soon as the signature, IHDR, chunk order or zlib stream is wrong, so most of every file
must be well formed. Small, deliberate mistakes inside an otherwise valid file are good,
because they exercise error handling.

Write one Python module that defines:

```python
def generate(rng: random.Random) -> bytes: ...
```

Start from this minimal generator, which is known to be correct, and extend it. Keep the
`chunk` helper as it is:

```python
import struct
import zlib


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def generate(rng):
    width, height = rng.randint(1, 32), rng.randint(1, 32)
    rows = b"".join(b"\x00" + bytes(rng.randrange(256) for _ in range(width * 3)) for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
```

Rules:

- Use only these modules: $allowed_imports.
- Take all randomness from `rng`. Do not read files, use the network or keep global state.
- Each call returns one complete file, at most 1 MiB. Keep images small (under 128x128).
- Compute chunk lengths and CRCs correctly (`zlib.crc32(type + data)`).
- Aim for at least 70% of outputs being structurally valid PNGs.
- Add two or three chunk types per generator, not all of them. Short, correct code beats
  long code: count the values you pass to every `struct.pack` call.

Chunk types in the corpus so far (type: files that contain it):

$chunk_stats

Chunk types that are rare or missing are where new coverage is most likely. Think about
the rules libpng checks for each of them (lengths, allowed values, ordering relative to
PLTE and IDAT, duplicates, interaction with the color type and bit depth).

$feedback

Reply with a single ```python code block and nothing else.
