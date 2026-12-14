import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

IGNORE = r"(contrib/|/usr/|/src/libpng/arm/|/src/libpng/intel/|/src/libpng/mips/|/src/libpng/powerpc/)"


def collect(binary: Path, corpus: Path, workdir: Path) -> dict:
    raw = workdir / "cov-%p.profraw"
    env = dict(os.environ, LLVM_PROFILE_FILE=str(raw))
    subprocess.run(
        [str(binary), "-runs=0", "-rss_limit_mb=2560", "-timeout=25", str(corpus)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    profiles = sorted(str(p) for p in workdir.glob("cov-*.profraw"))
    if not profiles:
        raise RuntimeError(f"no profile written for {corpus}")
    merged = workdir / "merged.profdata"
    subprocess.run(["llvm-profdata", "merge", "-sparse", *profiles, "-o", str(merged)], check=True)
    exported = subprocess.run(
        [
            "llvm-cov",
            "export",
            str(binary),
            f"-instr-profile={merged}",
            f"-ignore-filename-regex={IGNORE}",
            "-skip-expansions",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    data = json.loads(exported.stdout)["data"][0]
    totals = data["totals"]
    functions = sorted(
        {f["name"].split(":")[-1].removeprefix("OSS_FUZZ_") for f in data["functions"] if f["count"] > 0}
    )
    files = {
        Path(f["filename"]).name: {
            "lines": [f["summary"]["lines"]["covered"], f["summary"]["lines"]["count"]],
            "branches": [f["summary"]["branches"]["covered"], f["summary"]["branches"]["count"]],
        }
        for f in data["files"]
        if f["summary"]["lines"]["count"]
    }
    return {
        "corpus_files": sum(1 for p in corpus.iterdir() if p.is_file()),
        "lines": [totals["lines"]["covered"], totals["lines"]["count"]],
        "branches": [totals["branches"]["covered"], totals["branches"]["count"]],
        "functions": [totals["functions"]["covered"], totals["functions"]["count"]],
        "files": files,
        "covered_functions": functions,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay a corpus on the coverage build of libpng_read_fuzzer.")
    parser.add_argument("binary", type=Path)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        result = collect(args.binary, args.corpus, Path(tmp))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    lines, branches = result["lines"], result["branches"]
    print(
        f"{args.corpus}: {result['corpus_files']} files, "
        f"lines {lines[0]}/{lines[1]} ({100 * lines[0] / lines[1]:.2f}%), "
        f"branches {branches[0]}/{branches[1]} ({100 * branches[0] / branches[1]:.2f}%)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
