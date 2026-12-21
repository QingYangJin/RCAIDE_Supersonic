"""SU2 rigid-body forced-motion configuration and solver pilot."""
from __future__ import annotations

import argparse
import math
import subprocess
from pathlib import Path

from batch import MPI, ROOT, SU2, solve
from reduce import config

AXES = {"roll": 0, "pitch": 1, "yaw": 2, "heave": 2}


def vector(axis, value):
    return " ".join(f"{value:.10g}" if i == axis else "0" for i in range(3))


def parameters(base, kind, pilot):
    settings = config(base / "case.cfg")
    mach = float(settings["MACH_NUMBER"])
    temperature = float(settings["FREESTREAM_TEMPERATURE"])
    velocity = mach * math.sqrt(1.4 * 287.05 * temperature)
    length = 53.9602565 if kind in ("roll", "yaw") else 34.8472212710228
    omega = 2 * 0.06 * velocity / length
    steps_per_cycle = 64
    period = 2 * math.pi / omega
    diameter = math.radians(.5) * velocity / omega
    axis = AXES[kind]
    changes = dict(TIME_DOMAIN="YES", TIME_MARCHING="DUAL_TIME_STEPPING-2ND_ORDER",
                   TIME_ITER=str(4 if pilot else steps_per_cycle*4),
                   INNER_ITER=str(8 if pilot else 45),
                   TIME_STEP=f"{period / steps_per_cycle:.12g}", MAX_TIME=f"{5*period:.12g}",
                   GRID_MOVEMENT="RIGID_MOTION", MACH_MOTION=f"{mach:.12g}",
                   MOTION_ORIGIN=settings["REF_ORIGIN_MOMENT_X"] + " 0.0 0.0",
                   UNST_CFL_NUMBER="0", HISTORY_OUTPUT="( ITER, RMS_RES, AERO_COEFF )",
                   OUTPUT_WRT_FREQ="500", SCREEN_WRT_FREQ_INNER="8")
    if kind == "heave":
        changes.update(PLUNGING_OMEGA=vector(axis, omega), PLUNGING_AMPL=vector(axis, diameter))
    else:
        changes.update(PITCHING_OMEGA=vector(axis, omega), PITCHING_AMPL=vector(axis, .5))
    return changes


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("kind", choices=tuple(AXES))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    base = ROOT / args.base
    changes = parameters(base, args.kind, args.pilot or args.dry_run)
    if args.dry_run:
        settings = config(base / "case.cfg")
        settings.update(changes, RESTART_SOL="NO")
        settings.pop("ITER", None)
        filename = base / f"dry-{args.kind}.cfg"
        filename.write_text("".join(f"{key}= {value}\n" for key, value in settings.items()))
        raise SystemExit(subprocess.run([str(SU2), "-d", "-t", "1", filename.name],
                                        cwd=base).returncode)
    raise SystemExit(solve(f"{args.base}-{args.kind}-{'pilot' if args.pilot else 'unsteady'}",
                           base, changes, ranks=3))
