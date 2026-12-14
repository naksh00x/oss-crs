import pytest

from agent import sandbox
from generators.pngfmt import validate

GOOD = """
import struct
import zlib


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def generate(rng):
    width, height = rng.randint(1, 8), rng.randint(1, 8)
    rows = b"".join(b"\\x00" + bytes(rng.randrange(256) for _ in range(width)) for _ in range(height))
    return (
        b"\\x89PNG\\r\\n\\x1a\\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + chunk(b"tEXt", b"Comment\\x00" + bytes([rng.randrange(97, 123)]))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
"""


@pytest.mark.parametrize(
    "source, reason",
    [
        ("import os\ndef generate(rng):\n    return b''", "import of 'os'"),
        ("from subprocess import run\ndef generate(rng):\n    return b''", "import of 'subprocess'"),
        ("def generate(rng):\n    return open('/etc/passwd', 'rb').read()", "'open'"),
        ("def generate(rng):\n    return __builtins__", "'__builtins__'"),
        ("import random\ndef generate(rng):\n    return random._os.urandom(4)", "'_os'"),
        ("def generate(rng):\n    return getattr(rng, 'randbytes')(4)", "'getattr'"),
        ("def make(rng):\n    return b''", "generate(rng)"),
        ("def generate(rng)\n    return b''", "syntax error"),
    ],
)
def test_unsafe_or_broken_sources_are_rejected(source, reason):
    with pytest.raises(sandbox.Rejected, match=reason.replace("(", r"\(").replace(")", r"\)")):
        sandbox.check_source(source)


def test_good_generator_runs_and_is_deterministic():
    first = sandbox.run(GOOD, 40, seed=9)
    second = sandbox.run(GOOD, 40, seed=9)
    assert len(first.blobs) == 40 and first.failures == 0
    assert first.blobs == second.blobs
    assert all(validate(b).ok for b in first.blobs)


def test_exceptions_and_wrong_types_count_as_failures():
    source = (
        "def generate(rng):\n"
        "    if rng.random() < 0.5:\n"
        "        raise ValueError('nope')\n"
        "    return 'text'\n"
    )
    result = sandbox.run(source, 20)
    assert result.blobs == [] and result.failures == 20
    assert "ValueError: nope" in result.stderr
    assert "expected bytes" in result.stderr


def test_oversized_inputs_are_dropped():
    result = sandbox.run(
        "def generate(rng):\n    return bytes(2048)\n", 3, limits=sandbox.Limits(max_input_bytes=1024)
    )
    assert result.blobs == [] and "larger than 1024" in result.stderr


def test_endless_generator_is_stopped():
    limits = sandbox.Limits(seconds=2, cpu_seconds=5)
    result = sandbox.run("def generate(rng):\n    while True:\n        pass\n", 5, limits=limits)
    assert result.timed_out
    assert result.failures == 5


def test_missing_allowed_imports_are_added():
    source = "def generate(rng):\n    return zlib.compress(bytes([rng.randrange(256)]))\n"
    fixed, added = sandbox.add_missing_imports(source)
    assert added == ["zlib"]
    assert len(sandbox.run(fixed, 3).blobs) == 3


def test_import_repair_never_adds_blocked_modules():
    source = "def generate(rng):\n    return os.urandom(4) + zlib.compress(b'')\n"
    fixed, added = sandbox.add_missing_imports(source)
    assert added == ["zlib"]
    assert "import os" not in fixed


def test_import_repair_leaves_bound_names_alone():
    source = "import struct as zlib\ndef generate(rng, string=b''):\n    return string\n"
    assert sandbox.add_missing_imports(source) == (source, [])
