"""Refresh the Chapter 5 result tables as the submitted solver jobs progress."""
import argparse
import subprocess
import sys
import time

from reduce import ROOT


def refresh():
    for script in ("reduce.py", "reduce_cruise_balance.py", "reduce_motion.py"):
        subprocess.run([sys.executable, "-B", script], cwd=ROOT, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch-minutes", type=int, default=0)
    args = parser.parse_args()
    if args.watch_minutes < 0:
        parser.error("--watch-minutes must be nonnegative")
    deadline = time.monotonic() + 60 * args.watch_minutes
    while True:
        try:
            refresh()
        except (OSError, subprocess.CalledProcessError) as exc:
            if not args.watch_minutes:
                raise
            print("Refresh failed:", str(exc), flush=True)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(180, remaining))
