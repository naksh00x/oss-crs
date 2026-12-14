import argparse
import json
import os
import re
import shutil
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from string import Template

from generators.cli import store, write_seeds
from generators.pngfmt import iter_chunks, validate

from . import sandbox
from .llm import BudgetExceeded, Client, LLMError

PROMPTS = Path(__file__).with_name("prompts")
CODE_BLOCK = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL)


@dataclass
class Settings:
    corpus: Path
    log_dir: Path
    submit_dir: Path | None = None
    ready_file: Path | None = None
    fmt: str = "png"
    bootstrap: int = 1000
    rounds: int = 8
    samples: int = 300
    min_valid_rate: float = 0.6
    seed: int = 0


def chunk_types(blob: bytes) -> set[str]:
    try:
        return {c.kind.decode("latin-1") for c in iter_chunks(blob)}
    except ValueError:
        return set()


def extract_code(reply: str) -> str:
    blocks = CODE_BLOCK.findall(reply)
    if blocks:
        return max(blocks, key=len)
    if "def generate" in reply:
        return reply
    raise sandbox.Rejected("reply did not contain a python code block")


class EventLog:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path

    def write(self, event: str, **fields) -> None:
        record = {"time": round(time.time(), 3), "event": event, **fields}
        with self.path.open("a") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        summary = " ".join(f"{k}={v}" for k, v in fields.items() if not isinstance(v, (dict, list)))
        print(f"[decoder-hunter] {event} {summary}".rstrip(), flush=True)


class FormatAgent:
    def __init__(self, settings: Settings, client: Client | None, log: EventLog):
        self.settings = settings
        self.client = client
        self.log = log
        self.stats: Counter[str] = Counter()
        self.feedback = ""
        self.tokens = 0
        settings.corpus.mkdir(parents=True, exist_ok=True)
        if settings.submit_dir:
            settings.submit_dir.mkdir(parents=True, exist_ok=True)

    def _keep(self, blob: bytes) -> bool:
        if not store(self.settings.corpus, blob, self.settings.fmt):
            return False
        if self.settings.submit_dir:
            store(self.settings.submit_dir, blob, self.settings.fmt)
        self.stats.update(chunk_types(blob))
        return True

    def bootstrap(self) -> None:
        started = time.monotonic()
        written, valid = write_seeds(
            self.settings.fmt, self.settings.corpus, self.settings.bootstrap, self.settings.seed, 0.2
        )
        for path in self.settings.corpus.iterdir():
            if path.is_file() and not path.name.startswith("."):
                self.stats.update(chunk_types(path.read_bytes()))
                if self.settings.submit_dir:
                    shutil.copy2(path, self.settings.submit_dir / path.name)
        self.log.write(
            "bootstrap",
            written=written,
            valid=valid,
            seconds=round(time.monotonic() - started, 2),
            chunk_types=dict(self.stats.most_common()),
        )
        if self.settings.ready_file:
            self.settings.ready_file.parent.mkdir(parents=True, exist_ok=True)
            self.settings.ready_file.write_text(f"{written}\n")

    def prompt(self) -> str:
        template = Template((PROMPTS / f"{self.settings.fmt}.md").read_text())
        stats = "\n".join(f"- {kind}: {count}" for kind, count in sorted(self.stats.items()))
        return template.substitute(
            allowed_imports=", ".join(sorted(sandbox.ALLOWED_IMPORTS)),
            chunk_stats=stats or "- (empty corpus)",
            feedback=self.feedback,
        )

    def attempt(self, round_no: int) -> bool:
        assert self.client is not None
        reply = self.client.complete([{"role": "user", "content": self.prompt()}])
        self.tokens += reply.prompt_tokens + reply.completion_tokens
        source_dir = self.settings.log_dir / "generators"
        source_dir.mkdir(parents=True, exist_ok=True)

        try:
            code, repaired = sandbox.add_missing_imports(extract_code(reply.text))
            if repaired:
                self.log.write("repaired", round=round_no, added_imports=repaired)
            (source_dir / f"round-{round_no:02d}.py").write_text(code)
            result = sandbox.run(code, self.settings.samples, seed=self.settings.seed + round_no)
        except sandbox.Rejected as exc:
            self.feedback = f"Your previous generator was rejected before running: {exc}. Fix that first."
            self.log.write("rejected", round=round_no, reason=str(exc), tokens=self.tokens)
            return False

        reports = [validate(blob) for blob in result.blobs]
        valid = sum(r.ok for r in reports)
        rate = valid / self.settings.samples
        problems = Counter(p for r in reports for p in r.problems)
        top_problems = [f"{n}x {p}" for p, n in problems.most_common(5)]

        if rate < self.settings.min_valid_rate:
            notes = [f"Your previous generator produced only {valid}/{self.settings.samples} valid files."]
            if result.timed_out:
                notes.append("It ran out of time; make each call much cheaper.")
            if result.stderr:
                notes.append(f"Errors while running it:\n{result.stderr.strip()[-800:]}")
            if top_problems:
                notes.append("Most common structural problems:\n" + "\n".join(top_problems))
            notes.append(f"Here is the code that failed:\n```python\n{code[:6000]}\n```")
            self.feedback = "\n\n".join(notes)
            self.log.write(
                "discarded",
                round=round_no,
                valid=valid,
                samples=self.settings.samples,
                failures=result.failures,
                timed_out=result.timed_out,
                problems=top_problems,
                errors=result.stderr.strip().splitlines()[-3:],
                tokens=self.tokens,
            )
            return False

        before = set(self.stats)
        kept = sum(self._keep(blob) for blob in result.blobs)
        new_types = sorted(set(self.stats) - before)
        self.feedback = (
            f"Your previous generator was kept ({valid}/{self.settings.samples} valid, {kept} new files"
            + (f", new chunk types: {', '.join(new_types)}" if new_types else ", no new chunk types")
            + "). Write a different generator that targets other rare chunks or other checks."
        )
        self.log.write(
            "kept",
            round=round_no,
            valid=valid,
            samples=self.settings.samples,
            kept=kept,
            new_chunk_types=new_types,
            problems=top_problems,
            seconds=round(result.elapsed, 2),
            tokens=self.tokens,
        )
        return True

    def run(self) -> int:
        self.bootstrap()
        if self.client is None:
            self.log.write("llm_disabled", reason="OSS_CRS_LLM_API_URL is not set")
            return 0
        kept = 0
        for round_no in range(1, self.settings.rounds + 1):
            try:
                kept += self.attempt(round_no)
            except BudgetExceeded as exc:
                self.log.write("budget_exhausted", round=round_no, detail=str(exc)[:200])
                break
            except LLMError as exc:
                self.log.write("llm_error", round=round_no, detail=str(exc)[:300])
        self.log.write(
            "done",
            rounds=self.settings.rounds,
            kept_generators=kept,
            corpus=sum(1 for p in self.settings.corpus.iterdir() if not p.name.startswith(".")),
            tokens=self.tokens,
        )
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="decoder-hunter", description="Grow a format-aware seed corpus.")
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--log-dir", type=Path, required=True)
    parser.add_argument("--submit-dir", type=Path)
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--format", dest="fmt", default="png")
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--rounds", type=int, default=int(os.environ.get("DECODER_HUNTER_ROUNDS", 8)))
    parser.add_argument("--samples", type=int, default=300)
    parser.add_argument("--min-valid-rate", type=float, default=0.6)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--model", default=os.environ.get("DECODER_HUNTER_MODEL", "gpt-4.1"))
    args = parser.parse_args(argv)

    settings = Settings(
        corpus=args.corpus,
        log_dir=args.log_dir,
        submit_dir=args.submit_dir,
        ready_file=args.ready_file,
        fmt=args.fmt,
        bootstrap=args.bootstrap,
        rounds=args.rounds,
        samples=args.samples,
        min_valid_rate=args.min_valid_rate,
        seed=args.seed,
    )
    log = EventLog(settings.log_dir / "agent.jsonl")
    return FormatAgent(settings, Client.from_env(args.model), log).run()


if __name__ == "__main__":
    sys.exit(main())
