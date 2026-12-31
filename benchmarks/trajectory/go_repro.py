"""Demonstrate the Go log comparison mismatch without running a shell command."""

import json
import os

os.environ["REPO2RLENV_USAGE"] = "0"

from repo2rlenv.pipelines.pr_runtime import normalize_test_cmds_for_runtime
from repo2rlenv.pipelines.trajectory.families.repair import error_lines


def main():
    text = "--- FAIL: TestAdd (0.00s)\n"
    event = json.dumps({"Action": "output", "Test": "TestAdd", "Output": text})
    recorded = error_lines(text)
    raw = recorded & error_lines(event)
    decoded = recorded & error_lines(json.loads(event)["Output"])
    print("Runtime command:", normalize_test_cmds_for_runtime(["go test ./..."])[0])
    print("Shared error lines with JSON:", len(raw))
    print("Shared error lines with decoded Output:", len(decoded))
    if not recorded or raw or not decoded:
        raise SystemExit("Baseline behavior changed")


if __name__ == "__main__":
    main()
