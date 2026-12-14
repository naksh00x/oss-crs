import random

from generators import png
from generators.cli import main, write_seeds
from generators.pngfmt import iter_chunks, validate


def test_same_seed_gives_same_files():
    first = [png.generate(random.Random(3)) for _ in range(5)]
    second = [png.generate(random.Random(3)) for _ in range(5)]
    assert first == second


def test_without_faults_every_file_is_valid():
    rng = random.Random(11)
    reports = [validate(png.generate(rng, fault_rate=0.0)) for _ in range(300)]
    bad = [r.problems for r in reports if not r.ok]
    assert not bad, bad[:3]


def test_default_fault_rate_keeps_most_files_valid():
    rng = random.Random(5)
    valid = sum(validate(png.generate(rng)).ok for _ in range(500))
    assert 400 <= valid < 500


def test_generator_covers_rare_chunks():
    rng = random.Random(1)
    seen = set()
    for _ in range(400):
        seen.update(c.kind for c in iter_chunks(png.generate(rng)))
    for kind in (b"iCCP", b"sPLT", b"pCAL", b"sCAL", b"hIST", b"eXIf", b"iTXt", b"zTXt", b"cICP"):
        assert kind in seen


def test_write_seeds_skips_duplicates(tmp_path):
    written, valid = write_seeds("png", tmp_path, 50, 2, 0.2)
    again, _ = write_seeds("png", tmp_path, 50, 2, 0.2)
    assert written == len(list(tmp_path.iterdir()))
    assert 0 < valid <= written
    assert again == 0


def test_cli_reports_counts(tmp_path, capsys):
    assert main([str(tmp_path / "out"), "--count", "20", "--seed", "4"]) == 0
    assert "wrote 20 png seeds" in capsys.readouterr().out


def test_cli_prints_chunk_stats(tmp_path, capsys):
    assert main([str(tmp_path / "out"), "--count", "50", "--seed", "1", "--stats"]) == 0
    out = capsys.readouterr().out
    assert "chunk types, files per type:" in out
    assert "IHDR 50" in out and "IEND 50" in out
