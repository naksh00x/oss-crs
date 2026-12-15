# crs-decoder-hunter: proof of concept

This branch adds a new bug-finding CRS for image decoders to OSS-CRS, plus the scripts I used
to measure it against `crs-libfuzzer` on libpng. It is the proof of concept for my LFX
Mentorship 2027 Term 1 proposal.

| Part | Where | Status |
|---|---|---|
| PNG chunk parser and structural validator | `crs-decoder-hunter/generators/pngfmt.py` | done, tested |
| Structure-aware PNG seed generator (28 chunk types, 8 targeted faults) | `crs-decoder-hunter/generators/png.py` | done, tested |
| Sandbox for LLM-written generators | `crs-decoder-hunter/agent/sandbox.py`, `runner.py` | done, tested |
| Format agent on the OSS-CRS LiteLLM proxy (budget aware) | `crs-decoder-hunter/agent/format_agent.py` | done, tested, run with a local model |
| OSS-CRS packaging: `crs.yaml`, two run modules, builder | `crs-decoder-hunter/oss-crs`, `crs-decoder-hunter/bin` | done, run end to end |
| Example compose files (offline, hosted LLM, Ollama) | `example/crs-decoder-hunter` | done |
| Coverage evaluation | `poc/eval` | done |
| Coverage-gap agent, TIFF and WebP, triage | | planned for the term |

## How the CRS works

```
agent module                                  fuzzer module
  bootstrap 1000 seeds (built-in generator)     libCRS download-build-output build /out
  LLM rounds through LiteLLM                    unzip <harness>_seed_corpus.zip
    -> sandbox -> validator -> keep or drop     read <harness>.options (dict = png.dict)
  write kept seeds to /shared/corpus  ------->  libFuzzer -fork=N over project seeds,
  libCRS register-submit-dir seed               generated seeds and the exchange dir
```

Both modules share `/shared` through `libCRS register-shared-dir`. Seeds and PoVs go to the
exchange through `libCRS register-submit-dir`, so other CRSs in the same run can use them.

## Results on libpng

All runs use libpng at `1de8239f30b0` and the `libpng_read_fuzzer` harness. Coverage is
measured the same way for every run: the final corpus is replayed on a
`-fprofile-instr-generate` build and counted with `llvm-cov`.

### 1. Through OSS-CRS (one run each, 15 minutes, 4 cores, 5 GB)

| | crs-libfuzzer (before) | crs-decoder-hunter (after) |
|---|---|---|
| seed inputs libFuzzer started with | 1 | 367 (1206 files before dedup) |
| dictionary | none | `png.dict`, 28 entries |
| libFuzzer edges at the end (`cov`) | 886 | 1691 |
| line coverage of the submitted seeds | 3002/13237 (22.68%) | 5855/13237 (44.23%) |
| branch coverage of the submitted seeds | 1163/5826 (19.96%) | 2143/5826 (36.78%) |
| PoVs | 0 | 0 |

`crs-libfuzzer` looks for a seed directory named `<harness>_seed_corpus`, but OSS-Fuzz ships
`<harness>_seed_corpus.zip`, and it never reads the `.options` file that names the dictionary.
On libpng it starts almost from nothing. Most of the jump above comes from using what the
project already provides; the next table isolates what the generated seeds add on top.

### 2. Controlled trials (3 per arm, 15 minutes, one core each)

Both arms get the 206 project seeds and `png.dict`. The after arm also gets the 1000 generated
seeds (`python3 -m generators.cli seeds --count 1000 --seed 1`).

| median of 3 | before | after | change |
|---|---|---|---|
| line coverage | 42.93% | 44.28% | +1.36 pts |
| branch coverage | 35.22% | 36.83% | +1.61 pts |
| libFuzzer features (`ft`) | 5,511 | 6,537 | +1,026 |
| `png.c` branches | 311 | 372 | +61 |

The spread between trials is tiny (before: 42.90 to 42.96%). `png_icc_check_header` and
`png_icc_check_tag_table` are reached in every after trial and in no before trial, because the
project seeds have an `iCCP` chunk in 3 files and the generator has one in 288. Full numbers
are in `results/summary.md` and `results/trials.csv`.

### 3. The LLM loop with a local model

`example/crs-decoder-hunter/compose.ollama.yaml` runs the agent through the OSS-CRS LiteLLM
proxy against `qwen2.5-coder:7b` on Ollama, so the loop can be tried without an API key. The
model answers, the sandbox runs its code and the validator scores it, but a 7B model did not
write a generator that passes the 60% validity bar: its files put chunks after `IEND`, put
`PLTE` after `IDAT`, or crash in `struct.pack`. Those rounds are discarded and the errors go
back into the next prompt. The import repair and the starter generator in the prompt came out
of these runs. A hosted model is the next step.

## Reproduce

```bash
cd crs-decoder-hunter
python3 -m pytest -q
python3 -m generators.cli /tmp/seeds --count 1000 --seed 1 --stats

cd ..
uv run oss-crs prepare --compose-file example/crs-decoder-hunter/compose.offline.yaml
uv run oss-crs build-target --compose-file example/crs-decoder-hunter/compose.offline.yaml \
    --fuzz-proj-path <oss-fuzz>/projects/libpng --target-source-path <libpng checkout>
uv run oss-crs run --compose-file example/crs-decoder-hunter/compose.offline.yaml \
    --fuzz-proj-path <oss-fuzz>/projects/libpng --target-source-path <libpng checkout> \
    --target-harness libpng_read_fuzzer --timeout 900

docker build -t png-eval poc/eval
docker run --rm -v "$PWD/work:/work" png-eval bash -c \
    '/opt/eval/run-trials.sh /work/generated /work/trials && python3 /opt/eval/summarize.py /work/trials /work/results'
```

Run images are only rebuilt when their tag is missing, so remove the `crs-decoder-hunter`
images after changing the CRS code.

## Notes from running on an Apple Silicon Mac

- I followed the workarounds in issue #570: `DOCKER_DEFAULT_PLATFORM=linux/amd64` and
  `NIX_CONFIG="filter-syscalls = false"` in the build stage of `libCRS/deps.Dockerfile`.
- With Colima, runs that start LiteLLM fail because `TmpDockerCompose` writes the Postgres
  password under a hard-coded `/tmp`, which Colima does not share with its VM. Using
  `tempfile.gettempdir()` and pointing `TMPDIR` at a shared folder fixes it. I kept both changes
  out of this branch.

## Next

1. Run the agent with a hosted model and tune the prompt until generators are kept.
2. Add the coverage-gap agent that reads the coverage build and feeds uncovered functions back.
3. TIFF and WebP generators, simple triage with `libCRS run-pov`, and repeated campaigns against
   `crs-libfuzzer` and `buttercup-seed-gen`.
