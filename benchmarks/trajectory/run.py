"""Offline repair benchmark with an opt-in, anonymous public dataset downloader."""

import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import tempfile
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

os.environ["REPO2RLENV_USAGE"] = "0"

from repo2rlenv.pipelines.trajectory.families.repair import (
    INSTALL_COMMAND,
    TEST_FILE,
    Repair,
    find_project_root,
    is_fixable_failure,
    relative_to,
)
from repo2rlenv.pipelines.trajectory.pipeline import convert_sessions
from repo2rlenv.pipelines.trajectory.task import Reject
from repo2rlenv.pipelines.trajectory.trajectory import Trajectory

HERE = Path(__file__).resolve().parent
LIMIT = 75_000_000


def fetch(url, limit):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as stream:
                data = stream.read(limit + 1)
            if len(data) > limit:
                raise ValueError("source exceeds size limit")
            return data
        except OSError:
            if attempt == 3:
                raise RuntimeError("public download failed") from None
            time.sleep(2**attempt)


def read_input(row, cache, download, listings):
    digest = row["sha256"]
    target = cache / (digest + ".gz")
    if target.exists():
        with gzip.open(target, "rb") as f:
            data = f.read(LIMIT + 1)
    else:
        if not download:
            raise FileNotFoundError("missing cached file, see --download")
        repo = row["source"]
        rev = row["revision"]
        if repo not in listings:
            info = json.loads(
                fetch(f"https://huggingface.co/api/datasets/{repo}/revision/{rev}", 32_000_000)
            )
            if info["sha"] != rev:
                raise ValueError("unexpected dataset revision")
            listings[repo] = sorted(
                item["rfilename"]
                for item in info["siblings"]
                if item["rfilename"].endswith(".jsonl")
            )
        name = urllib.parse.quote(listings[repo][int(row["index"])])
        data = fetch(f"https://huggingface.co/datasets/{repo}/resolve/{rev}/{name}", LIMIT)
    if len(data) != int(row["bytes"]) or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("size or SHA-256 mismatch")
    if not target.exists():
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as f:
            f.write(gzip.compress(data, compresslevel=1))
        os.replace(f.name, target)
    return data


def native(data, agent):
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        kind = row.get("type")
        if agent == "codex" and kind == "response_item":
            return True
        if agent == "claude-code" and kind in {"user", "assistant"} and "message" in row:
            return True
        if agent == "pi" and kind in {"session", "message"}:
            return True
    return False


def convert(data, agent):
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "input.jsonl"
        src.write_bytes(data)
        dest = src.parent / "converted"
        dest.mkdir()
        [out] = convert_sessions(src, agent, dest, None)
        if "conversion_error" in json.loads(out.read_text(encoding="utf-8")):
            return None
        return Trajectory.load(out)


def rejection(runs, i, j):
    """Mirror the rejection order at 35e3285. Never change candidate selection."""
    if any(INSTALL_COMMAND.search(x.command) for x in runs[i + 1 : j]):
        return "install"
    root = find_project_root(runs[i], runs[j].files_before)
    if not root or chr(92) in root or re.match(r"^/?[A-Za-z]:", root):
        return "unknown_or_windows_root"
    a, b = (relative_to(root, runs[k].files_before) for k in (i, j))
    diff = {p for p in a.keys() | b.keys() if a.get(p) != b.get(p)}
    if not diff:
        return "no_diff"
    if all(TEST_FILE.search(p) for p in diff):
        return "test_only"
    return "other"


class Audit(Repair):
    def __init__(self):
        self.pairs = {}

    def pair_to_candidate(self, trajectory, runs, failure_index, success_index):
        i, j = failure_index, success_index
        candidate = super().pair_to_candidate(trajectory, runs, i, j)
        self.pairs[i, j] = "accepted" if candidate else rejection(runs, i, j)
        return candidate


def measure(data, agent, tasks):
    result = Counter(files=1)
    if not native(data, agent):
        return result
    result["native"] = 1
    t = convert(data, agent)
    if t is None:
        return result
    result["imported"] = 1
    result["nonempty"] = int(bool(t.steps))
    runs, _ = t.replay()
    result["replayed"] = 1
    result["with_shell"] = int(bool(runs))
    result["with_exit"] = int(any(r.exit_code is not None for r in runs))
    result["with_failure"] = int(any(is_fixable_failure(r) for r in runs))
    audit = Audit()
    candidates = audit.find_candidates(t)
    baseline = Repair().find_candidates(t)
    if list(map(audit.task_id, candidates)) != list(map(audit.task_id, baseline)):
        raise RuntimeError("instrumentation changed candidate selection")
    result["with_pair"] = int(bool(audit.pairs))
    result["with_candidate"] = int(bool(candidates))
    result["pairs"] = len(audit.pairs)
    result["candidates"] = len(candidates)
    result.update("pair_" + x for x in audit.pairs.values())
    for c in candidates:
        task = audit.task_id(c)
        if task in tasks:
            result["duplicate"] += 1
            continue
        tasks.add(task)
        try:
            audit.prepare(c)
        except Reject as exc:
            result["reject_" + exc.reason] += 1
            continue
        result["prepared"] += 1
        if "npm run check" in c.passing_run.command and all(
            "package.json" not in s for s in (c.files_at_failure, c.files_at_success)
        ):
            result["npm_check_missing_manifest"] += 1
    result["with_prepared"] = int(result["prepared"] > 0)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument(
        "--download",
        action="store_true",
        help="fetch missing public logs after reviewing source terms",
    )
    parser.add_argument("--source", help="restrict to a single dataset ID")
    parser.add_argument("--check", action="store_true", help="compare full run with expected.json")
    args = parser.parse_args()
    sources = json.loads((HERE / "sources.json").read_text())
    if args.source and (args.source not in sources or args.check):
        parser.error("use a known dataset ID and omit --check for a subset")
    args.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    totals, listings, seen, tasks = {}, {}, set(), set()
    with (HERE / "inputs.csv").open() as f:
        for i, row in enumerate(csv.DictReader(f), 1):
            if args.source and row["source"] != args.source:
                continue
            row["revision"] = sources[row["source"]]["revision"]
            try:
                data = read_input(row, args.cache, args.download, listings)
            except (OSError, ValueError, RuntimeError, IndexError) as e:
                raise SystemExit(f"input {i} ({row['source']}): {e}") from None
            if row["sha256"] in seen:
                raise SystemExit("duplicate input")
            seen.add(row["sha256"])
            agent = row["agent"]
            totals.setdefault(agent, Counter()).update(measure(data, agent, tasks))
    print(json.dumps(totals, indent=2, sort_keys=True))
    if args.check and json.loads((HERE / "expected.json").read_text()) != {
        k: dict(v) for k, v in totals.items()
    }:
        raise SystemExit("results differ from baseline")


if __name__ == "__main__":
    main()
