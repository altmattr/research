#!/usr/bin/env python3
"""Run the full research landscape update pipeline."""

from __future__ import annotations

import argparse
import fcntl
import subprocess
import sys
from pathlib import Path

from common import PROJECT_ROOT, ensure_dir, now_iso, write_log
from todo import add_task, render_file

SCRIPTS = PROJECT_ROOT / "scripts"


def run_step(name: str, args: list[str]) -> int:
    command = [sys.executable, str(SCRIPTS / name), *args]
    print(f"\n==> {' '.join(command)}", flush=True)
    write_log("update", "run: " + " ".join(command))
    result = subprocess.run(command, cwd=str(PROJECT_ROOT))
    if result.returncode != 0:
        write_log("update", f"step failed: {name} exit={result.returncode}")
        add_task(
            "other",
            f"Update step failed: {name} (exit {result.returncode})",
            action="Check the logs in state/logs and rerun the step.",
        )
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Run discover, review, summarise, and build.")
    parser.add_argument("--topic", help="Limit discovery and review to one topic id")
    parser.add_argument("--review-limit", type=int, help="Maximum papers to review per topic")
    parser.add_argument("--skip-discover", action="store_true")
    parser.add_argument("--skip-review", action="store_true")
    parser.add_argument("--skip-summarise", action="store_true")
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    ensure_dir(PROJECT_ROOT / "state")
    lock_path = PROJECT_ROOT / "state" / "update.lock"
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another update is already running", file=sys.stderr)
            return 1

        write_log("update", f"start {now_iso()}")
        common = ["--topic", args.topic] if args.topic else []
        failures = 0

        if not args.skip_discover:
            failures += run_step("discover.py", common + (["--dry-run"] if args.dry_run else []))

        if not args.skip_review:
            review_args = list(common)
            if args.review_limit:
                review_args += ["--limit", str(args.review_limit)]
            if args.dry_run:
                review_args.append("--dry-run")
            failures += run_step("review.py", review_args)

        if not args.skip_summarise and not args.dry_run:
            failures += run_step("summarise.py", common)

        if not args.skip_build and not args.dry_run:
            failures += run_step("build.py", [])

        render_file()
        write_log("update", f"finish {now_iso()} failures={failures}")
        return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
