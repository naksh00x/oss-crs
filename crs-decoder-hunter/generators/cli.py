import argparse
import hashlib
import random
import sys
from collections import Counter
from pathlib import Path

from . import png
from .pngfmt import iter_chunks, validate

FORMATS = {"png": png.generate}


def store(out_dir: Path, blob: bytes, suffix: str) -> bool:
    target = out_dir / f"{hashlib.sha1(blob).hexdigest()[:16]}.{suffix}"
    if target.exists():
        return False
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_bytes(blob)
    tmp.rename(target)
    return True


def write_seeds(fmt: str, out_dir: Path, count: int, seed: int, fault_rate: float) -> tuple[int, int]:
    generate = FORMATS[fmt]
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = valid = 0
    for _ in range(count):
        blob = generate(rng, fault_rate=fault_rate)
        if store(out_dir, blob, fmt):
            written += 1
            valid += validate(blob).ok
    return written, valid


def chunk_stats(out_dir: Path) -> Counter[str]:
    stats: Counter[str] = Counter()
    for path in out_dir.iterdir():
        if path.name.startswith("."):
            continue
        try:
            stats.update({c.kind.decode("latin-1") for c in iter_chunks(path.read_bytes())})
        except ValueError:
            continue
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="generators", description="Write format-aware seed files.")
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--format", choices=sorted(FORMATS), default="png")
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--fault-rate", type=float, default=0.2)
    parser.add_argument("--stats", action="store_true", help="print how many files contain each chunk type")
    args = parser.parse_args(argv)

    written, valid = write_seeds(args.format, args.out_dir, args.count, args.seed, args.fault_rate)
    print(f"wrote {written} {args.format} seeds to {args.out_dir} ({valid} structurally valid)")
    if args.stats:
        stats = chunk_stats(args.out_dir)
        print(f"{len(stats)} chunk types, files per type:")
        items = [f"{kind} {count}" for kind, count in sorted(stats.items())]
        for start in range(0, len(items), 7):
            print("  " + ", ".join(items[start : start + 7]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
