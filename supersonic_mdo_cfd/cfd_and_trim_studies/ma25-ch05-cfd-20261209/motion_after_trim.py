"""Run full forced-motion records only around checked cruise direct points."""
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import time

from batch import ROOT, solve
from forced_motion import parameters


def wait_for_cruise(name):
    folder = ROOT / name
    for _ in range(480):
        receipt = folder / "lift-pitch.json"
        if receipt.exists():
            data = json.loads(receipt.read_text())
            lo, hi = data["capacity_interval_m"]
            if abs(data["lift_residual_kn"]) <= 20 and lo <= data["cg_zero_pitch_m"] <= hi:
                return data["cg_zero_pitch_m"]
            return None
        time.sleep(30)
    return None


def motion_set(name, cg):
    for motion in ("pitch", "heave", "roll", "yaw"):
        folder = ROOT / name
        settings = parameters(folder, motion, pilot=False)
        settings["MOTION_ORIGIN"] = f"{cg:.9f} 0 0"
        settings["REF_ORIGIN_MOMENT_X"] = f"{cg:.9f}"
        print("START MOTION", name, motion, "centre", cg, flush=True)
        code = solve(f"{name}-{motion}-unsteady", folder, settings, ranks=5)
        if code:
            print("MOTION FAILED", name, motion, code, flush=True)


def study(name):
    cg = wait_for_cruise(name)
    if cg is None:
        print("HOLD MOTION", name, "direct point did not meet load conditions", flush=True)
        return
    motion_set(name, cg)


if __name__ == "__main__":
    for name in ("cruise-h24.3-direct", "cruise-h26-direct"):
        study(name)
