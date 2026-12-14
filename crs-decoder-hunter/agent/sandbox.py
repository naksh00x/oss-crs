import ast
import resource
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

ALLOWED_IMPORTS = frozenset(
    {
        "binascii",
        "collections",
        "dataclasses",
        "enum",
        "functools",
        "itertools",
        "math",
        "random",
        "string",
        "struct",
        "typing",
        "zlib",
    }
)
BLOCKED_NAMES = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "getattr",
        "globals",
        "input",
        "locals",
        "open",
        "setattr",
        "vars",
    }
)
RUNNER = Path(__file__).with_name("runner.py")


class Rejected(ValueError):
    pass


@dataclass
class Limits:
    seconds: float = 30
    cpu_seconds: int = 30
    memory_mb: int = 512
    max_input_bytes: int = 1 << 20


@dataclass
class Result:
    blobs: list[bytes] = field(default_factory=list)
    failures: int = 0
    elapsed: float = 0.0
    stderr: str = ""
    timed_out: bool = False


def check_source(source: str) -> None:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise Rejected(f"syntax error on line {exc.lineno}: {exc.msg}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                raise Rejected("relative imports are not allowed")
            modules = [node.module or ""]
        else:
            modules = []
        for module in modules:
            if module.split(".")[0] not in ALLOWED_IMPORTS:
                raise Rejected(f"import of {module!r} is not allowed")

        if isinstance(node, ast.Name) and (node.id in BLOCKED_NAMES or node.id.startswith("__")):
            raise Rejected(f"use of {node.id!r} is not allowed")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise Rejected(f"access to attribute {node.attr!r} is not allowed")

    if not any(isinstance(node, ast.FunctionDef) and node.name == "generate" for node in tree.body):
        raise Rejected("source must define a top-level generate(rng) function")


def add_missing_imports(source: str) -> tuple[str, list[str]]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source, []
    bound: set[str] = set()
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.Name):
            (used if isinstance(node.ctx, ast.Load) else bound).add(node.id)
    missing = sorted((used - bound) & ALLOWED_IMPORTS)
    if not missing:
        return source, []
    return "".join(f"import {name}\n" for name in missing) + source, missing


def _limit(limits: Limits):
    wanted = (
        (resource.RLIMIT_CPU, limits.cpu_seconds),
        (resource.RLIMIT_AS, limits.memory_mb << 20),
        (resource.RLIMIT_FSIZE, 256 << 20),
        (resource.RLIMIT_CORE, 0),
    )

    def apply() -> None:
        for kind, value in wanted:
            try:
                resource.setrlimit(kind, (value, value))
            except (ValueError, OSError):
                pass

    return apply


def _read_blobs(path: Path) -> list[bytes]:
    data = path.read_bytes() if path.exists() else b""
    blobs, offset = [], 0
    while offset + 4 <= len(data):
        (size,) = struct.unpack_from(">I", data, offset)
        offset += 4
        if offset + size > len(data):
            break
        blobs.append(data[offset : offset + size])
        offset += size
    return blobs


def run(source: str, count: int, seed: int = 0, limits: Limits | None = None) -> Result:
    check_source(source)
    limits = limits or Limits()
    with tempfile.TemporaryDirectory(prefix="decoder-hunter-") as tmp:
        work = Path(tmp)
        (work / "candidate.py").write_text(source)
        output = work / "out.bin"
        command = [
            sys.executable,
            "-I",
            "-S",
            str(RUNNER),
            str(work / "candidate.py"),
            str(seed),
            str(count),
            str(limits.max_input_bytes),
            str(output),
        ]
        started = time.monotonic()
        result = Result()
        try:
            proc = subprocess.run(
                command,
                cwd=work,
                env={"PYTHONHASHSEED": "0"},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=limits.seconds,
                preexec_fn=_limit(limits),
            )
            result.stderr = proc.stderr[-2000:]
            if proc.returncode != 0 and not result.stderr:
                result.stderr = f"runner exited with status {proc.returncode}"
        except subprocess.TimeoutExpired as exc:
            result.timed_out = True
            result.stderr = (exc.stderr or b"").decode(errors="replace")[-2000:]
        result.elapsed = time.monotonic() - started
        result.blobs = _read_blobs(output)
        result.failures = count - len(result.blobs)
    return result
