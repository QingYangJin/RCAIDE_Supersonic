"""Bounded wing study on the expanded CST shell and matched SU2 meshes."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from itertools import product
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "ma35-cst-exposed-wing-20261129"
sys.path.insert(0, str(SOURCE / "forebody-wing-incidence"))
import geometry_designs as geom
import experiment as exp

RUNS = HERE / "cases"
RUNS.mkdir(exist_ok=True)
exp.HERE = RUNS
FORE = -.5
BOUNDS = ((-2., 2.), (-3., 3.), (-3., 3.))
HIGH = (3., 4., 5.)
LOW = (3., 6.5, 10.)
OLD = (3.9, -.5, -1.)
ZERO = (0., 0., 0.)
VARIABLES = ("wing_deg", "t1_deg", "t2_deg")
OBJECTIVES = ("mean_cruise_ld_p", "mean_cruise_cl", "mean_low_cl")
AXIAL = [tuple(end if j == axis else 0. for j in range(3))
         for axis, ends in enumerate(BOUNDS) for end in ends]
CORNERS = list(product(*BOUNDS))
# Include the incidence-limited transfer of the old design and CW twist gradients.
DESIGNS = [ZERO, (2., -.5, -1.), *AXIAL, *CORNERS, (2., 1.5, 1.5), (1., .75, 1.5)]

def root(x, fore=FORE):
    return RUNS / geom.name(fore, *x)

def prepare(x):
    if not all(a <= v <= b for v, (a, b) in zip(x, BOUNDS)):
        raise ValueError(f"Out-of-range design: {x}")
    result = geom.build_design(FORE, *x)
    if result["status"] == "passed":
        mesh(root(x))

def mesh(folder):
    with (folder / "mesh.log").open("w", encoding="utf-8") as log:
        result = subprocess.run([sys.executable, "-B", __file__, "mesh", folder.name],
                                stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"Meshing failed: {folder / 'mesh.log'}")

def reused_mesh(folder, original):
    target = folder / exp.VARIANT / exp.LEVEL
    target.mkdir(parents=True, exist_ok=True)
    original = original / exp.VARIANT / exp.LEVEL
    for name in ("fluid.su2", "mesh.json"):
        if (original / name).is_file() and not (target / name).exists():
            os.link(original / name, target / name)

def case_path(folder, mach, a, level="coarse"):
    return folder / exp.VARIANT / level / f"M{mach:g}-a{a:+05.2f}"

def run_case(folder, mach, a, iterations=None, ranks=3, level="coarse", muscl=False):
    iterations = iterations or (250 if mach == 3.5 else 400)
    case = case_path(folder, mach, a, level)
    if muscl:
        case = case.with_name(case.name + "-m2")
    result_path = case / "result.json"
    if result_path.is_file():
        saved = json.loads(result_path.read_text())
        if saved["stable"] and saved["iter_limit"] >= iterations:
            return saved
    case.mkdir(parents=True, exist_ok=True)
    if not (case.parent / "fluid.su2").is_file():
        raise FileNotFoundError(case.parent / "fluid.su2")
    speed = .2 * exp.solve.SOUND_SL
    rad = math.radians(a)
    cruise = mach == 3.5
    cfg = {
        "SOLVER": "EULER" if cruise else "INC_EULER",
        "MATH_PROBLEM": "DIRECT", "SYSTEM_MEASUREMENTS": "SI",
        "MACH_NUMBER": mach, "AOA": a, "SIDESLIP_ANGLE": 0.,
        "REF_ORIGIN_MOMENT_X": 44.816, "REF_ORIGIN_MOMENT_Y": 0.,
        "REF_ORIGIN_MOMENT_Z": 0., "REF_LENGTH": exp.CREF, "REF_AREA": exp.SREF,
        "MARKER_EULER": "( airframe )", "MARKER_FAR": "( farfield )",
        "MARKER_MONITORING": "( airframe )", "MARKER_PLOTTING": "( airframe )",
        "NUM_METHOD_GRAD": "WEIGHTED_LEAST_SQUARES", "CFL_NUMBER": 3 if cruise else 8,
        "CFL_ADAPT": "NO",
        "ITER": iterations, "CONV_NUM_METHOD_FLOW": "HLLC" if cruise else "FDS",
        "MUSCL_FLOW": "YES" if muscl else "NO", "SLOPE_LIMITER_FLOW": "VENKATAKRISHNAN",
        "TIME_DISCRE_FLOW": "EULER_IMPLICIT", "LINEAR_SOLVER": "FGMRES",
        "LINEAR_SOLVER_PREC": "ILU", "LINEAR_SOLVER_ITER": 8,
        "LINEAR_SOLVER_ERROR": "1E-5", "MESH_FILENAME": "../fluid.su2", "MESH_FORMAT": "SU2",
        "CONV_FILENAME": "history", "RESTART_FILENAME": "restart.dat",
        "OUTPUT_FILES": "( RESTART )", "HISTORY_OUTPUT": "( ITER, RMS_RES, AERO_COEFF )",
        "SCREEN_OUTPUT": f"( INNER_ITER, {'RMS_DENSITY' if cruise else 'RMS_PRESSURE'}, LIFT, DRAG, MOMENT_Y )",
        "SCREEN_WRT_FREQ_INNER": 25, "CONV_RESIDUAL_MINVAL": -9,
    }
    if cruise:
        cfg.update(FREESTREAM_PRESSURE=18462.7 / (.5 * 1.4 * mach**2),
                   FREESTREAM_TEMPERATURE=222.65, REF_DIMENSIONALIZATION="FREESTREAM_VEL_EQ_ONE")
    else:
        cfg.update(INC_DENSITY_INIT=1.225, INC_TEMPERATURE_INIT=288.15, INC_NONDIM="INITIAL_VALUES",
                   REF_VELOCITY=speed, INC_VELOCITY_INIT=f"( {speed*math.cos(rad)}, 0, {speed*math.sin(rad)} )")
    if muscl:
        warm = case_path(folder, mach, a, level)
        if (warm / "restart.dat").exists():
            cfg.update(RESTART_SOL="YES", SOLUTION_FILENAME=f"../{warm.name}/restart.dat")
    (case / "case.cfg").write_text("".join(f"{key}= {value}\n" for key, value in cfg.items()))
    command = [str(exp.solve.SU2), "-t", "1", "case.cfg"]
    if ranks > 1:
        command = [shutil.which("mpiexec"), "-n", str(ranks), *command]
    print("START", folder.name, mach, a, level, muscl, flush=True)
    with (case / "solver.log").open("w", encoding="utf-8") as log:
        status = subprocess.run(command, cwd=case, stdout=log, stderr=subprocess.STDOUT).returncode
    rec = dict(mach=mach, alpha_deg=a, iter_limit=iterations, exit_code=status,
               stable=False, mesh=level, order=2 if muscl else 1, case=str(case.relative_to(HERE)))
    if status == 0:
        read_history(case / "history.csv", rec, cruise)
    result_path.write_text(json.dumps(rec, indent=2, allow_nan=False))
    print("END", folder.name, rec, flush=True)
    return rec

def read_history(path, rec, cruise):
    with path.open(newline="") as stream:
        reader = csv.reader(stream, skipinitialspace=True)
        cols = [name.strip() for name in next(reader)]
        history = np.array([list(map(float, row)) for row in reader])
    if len(history) < 30 or not np.isfinite(history[-30:]).all():
        return
    tail = history[-30:]
    cl, cd, cm = [float(np.mean(tail[:, cols.index(k)])) for k in ("CL", "CD", "CMy")]
    spans = [float(np.ptp(tail[:, cols.index(k)])) for k in ("CL", "CD", "CMy")]
    res = cols.index("rms[Rho]" if cruise else "rms[P]")
    drop = float(history[0, res] - history[-1, res])
    stable = bool(drop >= 2 and max(spans[:2]) <= 3e-4 and (cd > 0 or not cruise))
    rec.update(cl=cl, cd_p=cd, cm=cm, cl_span=spans[0], cd_span=spans[1], cm_span=spans[2],
               residual_drop=drop, iterations=len(history), stable=stable)
    if cd > 0:
        rec["ld_p"] = cl / cd

def existing_refs():
    orig = SOURCE / "forebody-wing-incidence"
    old = root(OLD)
    zero = root(ZERO, 0.)
    reused_mesh(old, orig / old.name)
    reused_mesh(zero, orig / "baseline")
    return [old, zero]

def pool_cases(jobs, workers, ranks):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_case, f, m, a, ranks=ranks): (f, m, a) for f, m, a in jobs}
        for task in as_completed(futures):
            try:
                task.result()
            except Exception as error:
                print("ERROR", futures[task], repr(error), flush=True)

def generate_and_run(xs, workers, ranks, hi=HIGH, lo=LOW, level="coarse"):
    # Run each Gmsh instance in its own process.
    builder = [sys.executable, "-B", __file__, "prepare"] if level == "coarse" else [
        sys.executable, "-B", str(HERE / "quick_mesh.py")]
    with ThreadPoolExecutor(max_workers=2) as mesher, ThreadPoolExecutor(max_workers=workers) as solver:
        pending = {mesher.submit(subprocess.run,
                    [*builder, *map(str, x)],
                    check=True): x for x in xs}
        cases = {}
        for task in as_completed(pending):
            x = pending[task]
            try:
                task.result()
            except Exception as error:
                print("GEOMETRY ERROR", x, repr(error), flush=True)
                continue
            folder = root(x)
            if (folder / exp.VARIANT / level / "fluid.su2").exists():
                for mach, angles in ((3.5, hi), (.2, lo)):
                    for a in angles:
                        cases[solver.submit(run_case, folder, mach, a, ranks=ranks, level=level)] = (x, mach, a)
        for task in as_completed(cases):
            try:
                task.result()
            except Exception as error:
                print("SOLVER ERROR", cases[task], repr(error), flush=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "mesh", "pilot", "screen", "add", "quick"))
    parser.add_argument("args", nargs="*")
    parser.add_argument("--workers", type=int, default=7)
    parser.add_argument("--ranks", type=int, default=3)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(tuple(map(float, args.args)))
    elif args.action == "mesh":
        geom.build_mesh(RUNS / args.args[0])
    elif args.action == "pilot":
        old, zero = existing_refs()
        pool_cases([(f, .2, a) for f in (zero, old) for a in LOW], args.workers, args.ranks)
    elif args.action == "screen":
        generate_and_run(DESIGNS, args.workers, args.ranks)
    else:
        level = "screen" if args.action == "quick" else "coarse"
        generate_and_run(json.loads(Path(args.args[0]).read_text()), args.workers, args.ranks, level=level)

if __name__ == "__main__":
    main()

