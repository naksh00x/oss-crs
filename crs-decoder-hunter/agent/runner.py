import importlib.util
import random
import struct
import sys
import traceback


def exception_name(exc: Exception) -> str:
    kind = type(exc)
    if kind.__module__ in ("builtins", "__main__"):
        return kind.__qualname__
    return f"{kind.__module__}.{kind.__qualname__}"


def main() -> int:
    source, seed, count, max_size, output = sys.argv[1:6]
    seed, count, max_size = int(seed), int(count), int(max_size)

    spec = importlib.util.spec_from_file_location("candidate", source)
    if spec is None or spec.loader is None:
        print(f"cannot load {source}", file=sys.stderr)
        return 3
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        traceback.print_exc(limit=3)
        return 3

    errors = {}
    with open(output, "wb") as out:
        for index in range(count):
            rng = random.Random(seed * 1_000_003 + index)
            try:
                blob = module.generate(rng)
            except Exception as exc:
                key = f"{exception_name(exc)}: {exc}"[:200]
                errors[key] = errors.get(key, 0) + 1
                continue
            if not isinstance(blob, (bytes, bytearray)):
                key = f"generate returned {type(blob).__name__}, expected bytes"
                errors[key] = errors.get(key, 0) + 1
                continue
            if len(blob) > max_size:
                key = f"input larger than {max_size} bytes"
                errors[key] = errors.get(key, 0) + 1
                continue
            out.write(struct.pack(">I", len(blob)))
            out.write(blob)
            out.flush()

    for message, times in sorted(errors.items(), key=lambda item: -item[1])[:5]:
        print(f"{times}x {message}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
