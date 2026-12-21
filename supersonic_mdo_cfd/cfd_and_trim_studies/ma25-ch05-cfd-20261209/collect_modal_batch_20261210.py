
"""Collect the existing Chapter 5 CFD batch and reduce it after each completed wave."""
import json
import subprocess
import sys
import time

from modal_audit_20261210 import ROOT

NAMES = (
    "modal24-yaw-64steps-90inner", "modal24-yaw-128steps-90inner",
    "modal24-sway-64steps-90inner",
    "modalhb24-pitch-3phase-continued", "modalhb24-pitch-3phase-amp0.5",
    "modalhb24-heave-3phase-amp1.0", "modalhb24-heave-3phase-amp0.5",
    "modalhb24-pitch-3phase-amp1.0", "modal24-fine-alpha-neg", "modal24-fine-alpha-pos",
)

def receipts():
    returned = {}
    for name in NAMES:
        mark = ROOT / name / "solver-exit.json"
        if mark.is_file():
            try:
                returned[name] = json.loads(mark.read_text())["returncode"]
            except (ValueError,KeyError,OSError):
                pass
    return returned

def main():
    recorded = receipts()
    while len(recorded) != len(NAMES):
        current = receipts()
        if current != recorded:
            subprocess.run([sys.executable, "-B", str(ROOT/"publish_modal_record_20261210.py")],
                           cwd=ROOT, check=True)
            for name in current.keys() - recorded.keys():
                print("SOLVER_EXIT",name,current[name],flush=True)
            recorded = current
        if len(recorded) != len(NAMES):
            time.sleep(25)
    raise SystemExit(int(any(recorded.values())))

if __name__ == "__main__":
    main()
