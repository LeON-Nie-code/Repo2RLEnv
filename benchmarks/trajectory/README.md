# From agent logs to repair candidates

This is an independent, read-only benchmark of Repo2RLEnv's [repair family](https://github.com/huggingface/Repo2RLEnv/blob/35e328524d5894bf02b1bfa583d97ebf64ddb1af/src/repo2rlenv/pipelines/trajectory/families/repair.py) at `35e3285`. It measures what the pipeline can reconstruct from public logs alone. It stops at `Repair.prepare`. No recorded commands are executed, no images are built and no model API is needed.

## Results

Each cell counts files once, even if a file contains several repairs.

| Stage | Codex | Claude Code | Pi | Total |
|---|---:|---:|---:|---:|
| Selected JSONL files | 288 | 134 | 760 | 1,182 |
| Contain a recognized event | 284 | 132 | 758 | 1,174 |
| Converted and loaded | 257 | 132 | 758 | 1,147 |
| Replay returned without an exception | 257 | 132 | 758 | 1,147 |
| At least one step | 257 | 91 | 758 | 1,106 |
| Shell command | 126 | 79 | 574 | 779 |
| Known exit code | 120 | 79 | 573 | 772 |
| Failure matching the repair filters | 28 | 14 | 106 | 148 |
| Matching check later passed | 9 | 5 | 47 | 61 |
| Repair candidate | 2 | 0 | 5 | 7 |
| Candidate passed static preparation | 1 | 0 | 5 | 6 |

The 61 files with matching checks contained **75 distinct failure/success pairs**. The table below counts pairs.

| Outcome | Codex | Claude Code | Pi | Total |
|---|---:|---:|---:|---:|
| No visible project diff | 9 | 5 | 42 | 56 |
| Only test files changed | 2 | 2 | 6 | 10 |
| Intervening install | 0 | 0 | 1 | 1 |
| Candidate | 2 | 0 | 6 | 8 |

Seven of eight candidates passed static preparation. One Codex fix changed check configuration. All six Pi candidates used `npm run check` and lacked the root `package.json` in both snapshots. A missing file in a snapshot does not establish what a full environment build would produce.

## Reproduce

Use Python 3.13 and uv. The tested interpreter was CPython 3.13.5. The branch retains the baseline source and lockfile.

```sh
git clone --single-branch --branch benchmark/trajectory-repair-v1 https://github.com/LeON-Nie-code/Repo2RLEnv.git
cd Repo2RLEnv
uv sync --frozen --no-dev --python 3.13
B=benchmarks/trajectory
CACHE="$HOME/.cache/repo2rlenv-trajectory-v1"
.venv/bin/python "$B/go_repro.py"
```

The synthetic example needs no dataset. At this revision, `go test ./...` becomes `go test -json -count=1 ./...`. An identical test failure has zero shared error lines when compared to the JSON event and one after extracting its Output field. This isolates a comparison behavior without simulating an entire Go build.

**Before downloading**, review [the sources and their terms](SOURCES.md). Public logs may contain personal data, credentials or third-party code. Use a private cache outside the checkout, avoid sharing logs and only fetch sources you are authorized to process. The full selection is about 847 MB before local compression.

```sh
# Optional single-source run
.venv/bin/python "$B/run.py" --cache "$CACHE" --download --source nielsr/r3al-vit-quantization-codex-trace

# Full selection, including the sources without a standard license tag
.venv/bin/python "$B/run.py" --cache "$CACHE" --download --check

# Repeat offline using the same cache
.venv/bin/python "$B/run.py" --cache "$CACHE" --check
```

The downloader uses anonymous Hugging Face requests. Rerun with `--download` to resume. If a source becomes unavailable or a digest changes, the full run stops. `--check` compares all aggregate counters with [expected.json](expected.json). Omitted event counters are zero. To compare another checkout, run this script with that checkout's source on PYTHONPATH and omit `--check`. Review the rejection classifier if the upstream filters change.

## Method and limitations

- [inputs.csv](inputs.csv) fixes the sample. Each index is zero-based in the sorted list of all paths ending in `.jsonl` at the [pinned dataset revision](sources.json). Size and SHA-256 cover the original bytes. No file contents or session filenames are included. The sample uses selected public sources, some subsampled, and excludes files at or above 75 MB. All 1,182 digests are distinct.
- A recognized event means a Codex response_item, a Claude Code user or assistant record with a message, or a Pi session or message. This is a format screen. Logs may be truncated, transformed, related to each other or unsuitable for repair tasks. The two Pi sources cover related projects. Agent columns are not a quality ranking.
- The harness calls convert_sessions, Trajectory.load, replay, Repair.find_candidates and prepare directly. Replay reconstructs state from observations. Empty conversions count as imported. The harness skips the optional scanner and the CLI generation stages.
- A pair is keyed by its two shell-run indices within a file. The audit counts repeated visits once and checks candidate IDs against uninstrumented discovery. A missing diff can reflect an unchanged project, unavailable initial state or incomplete replay. Candidate IDs are deduplicated before preparation.

## Separate local follow-up

One Codex Go repair passed an Oracle (1) and NOP (0) trial with Harbor 0.28.0 after local changes to the image, cache directory and Go JSON error comparison. Docker Compose enforced network isolation on that host. This was a manual diagnostic. The scripts here do not reproduce those trials or estimate the default Harbor pass rate.
