import argparse
import csv
import json
import re
import statistics
import sys
from pathlib import Path

DONE = re.compile(r"DONE\s+cov: (\d+) ft: (\d+) corp: (\d+)/")
STAT = re.compile(r"stat::(\w+):\s+(\d+)")
FILES = ("pngrutil.c", "png.c", "pngset.c", "pngread.c", "pngrtran.c")


def pct(pair: list[int]) -> float:
    return 100 * pair[0] / pair[1] if pair[1] else 0.0


def load_trial(path: Path) -> dict:
    cov = json.loads((path / "coverage.json").read_text())
    log = (path / "fuzz.log").read_text(errors="replace")
    done = DONE.findall(log)
    stats = dict(STAT.findall(log))
    exit_file = path / "fuzz.exit"
    arm, trial = path.name.rsplit("-", 1)
    return {
        "arm": arm,
        "trial": int(trial),
        "initial_corpus": int((path / "initial-count").read_text()),
        "final_corpus": cov["corpus_files"],
        "execs": int(stats.get("number_of_executed_units", 0)),
        "libfuzzer_cov": int(done[-1][0]) if done else 0,
        "libfuzzer_ft": int(done[-1][1]) if done else 0,
        "lines": cov["lines"][0],
        "lines_total": cov["lines"][1],
        "branches": cov["branches"][0],
        "branches_total": cov["branches"][1],
        "functions": cov["functions"][0],
        "functions_total": cov["functions"][1],
        "exit": exit_file.read_text().strip() if exit_file.exists() else "0",
        "files": cov["files"],
        "covered_functions": set(cov["covered_functions"]),
    }


def median(rows: list[dict], key: str) -> float:
    return statistics.median(r[key] for r in rows)


def write_csv(rows: list[dict], target: Path) -> None:
    fields = [k for k in rows[0] if k not in ("files", "covered_functions")]
    with target.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def markdown(arms: dict[str, list[dict]], budget: str) -> str:
    before, after = arms["before"], arms["after"]
    total_lines = before[0]["lines_total"]
    total_branches = before[0]["branches_total"]
    out = [
        f"# libpng_read_fuzzer: {len(before)} trials per arm, {budget} each",
        "",
        "Median of the trials. Coverage is measured by replaying each final corpus on the",
        "`-fprofile-instr-generate` build, so both arms are counted the same way.",
        "",
        "| | before (libpng seeds) | after (seeds + generated) | change |",
        "|---|---|---|---|",
    ]
    for label, key, total in (
        ("line coverage", "lines", total_lines),
        ("branch coverage", "branches", total_branches),
    ):
        b, a = median(before, key), median(after, key)
        out.append(
            f"| {label} | {b:.0f}/{total} ({100 * b / total:.2f}%) "
            f"| {a:.0f}/{total} ({100 * a / total:.2f}%) | +{a - b:.0f} ({100 * (a - b) / total:+.2f} pts) |"
        )
    for label, key in (
        ("functions hit", "functions"),
        ("libFuzzer edges (cov)", "libfuzzer_cov"),
        ("libFuzzer features (ft)", "libfuzzer_ft"),
        ("starting corpus", "initial_corpus"),
        ("final corpus", "final_corpus"),
        ("executions", "execs"),
    ):
        b, a = median(before, key), median(after, key)
        out.append(f"| {label} | {b:,.0f} | {a:,.0f} | {a - b:+,.0f} |")

    out += ["", "## Per file (median lines / branches)", "", "| file | before | after |", "|---|---|---|"]
    for name in FILES:
        if name not in before[0]["files"]:
            continue
        cells = []
        for rows in (before, after):
            lines = statistics.median(r["files"][name]["lines"][0] for r in rows)
            branches = statistics.median(r["files"][name]["branches"][0] for r in rows)
            total = rows[0]["files"][name]["lines"][1]
            cells.append(f"{lines:.0f}/{total} lines, {branches:.0f} branches")
        out.append(f"| {name} | {cells[0]} | {cells[1]} |")

    only_after = set.intersection(*(r["covered_functions"] for r in after)) - set.union(
        *(r["covered_functions"] for r in before)
    )
    only_before = set.intersection(*(r["covered_functions"] for r in before)) - set.union(
        *(r["covered_functions"] for r in after)
    )
    out += ["", "## Functions reached in every after trial and in no before trial", ""]
    out += [f"- `{name}`" for name in sorted(only_after)] or ["- none"]
    out += ["", "## Functions reached in every before trial and in no after trial", ""]
    out += [f"- `{name}`" for name in sorted(only_before)] or ["- none"]
    crashed = [f"{r['arm']}-{r['trial']}" for r in before + after if r["exit"] != "0"]
    if crashed:
        out += ["", f"Trials that stopped early: {', '.join(crashed)}"]
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize run-trials.sh output.")
    parser.add_argument("trials", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--budget", default="15 minutes")
    args = parser.parse_args()

    rows = [load_trial(p) for p in sorted(args.trials.iterdir()) if (p / "coverage.json").exists()]
    arms = {"before": [r for r in rows if r["arm"] == "before"], "after": [r for r in rows if r["arm"] == "after"]}
    if not arms["before"] or not arms["after"]:
        print(f"no finished trials for both arms in {args.trials}", file=sys.stderr)
        return 1

    args.results.mkdir(parents=True, exist_ok=True)
    write_csv(rows, args.results / "trials.csv")
    report = markdown(arms, args.budget)
    (args.results / "summary.md").write_text(report)
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
