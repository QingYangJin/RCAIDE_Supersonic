"""Run SU2 pressure-load cases on matched full-span meshes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import math
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
SU2 = Path("D:/Program Files/CFD/SU2-v8.5.0-win64-mpi/win64-mpi/bin/SU2_CFD.exe")
REF = dict(area=710.6094, chord=32.679, span=36.2578)
GAMMA, GAS, GRAVITY = 1.4, 287.05, 9.80665
SOUND_SL = math.sqrt(GAMMA * GAS * 288.15)
CONDITIONS = {
    "C": dict(mach=3.5, altitude=26000, temperature=222.65, dynamic_pressure=18462.7,
              alpha=4.6, mass=351238, cg=44.816, report_cl=0.274,
              report=[-.1054,-.72,-.058,.046], alpha_source="chapter 4 cruise design angle"),
    "B": dict(mach=.85, altitude=11000, temperature=216.65, dynamic_pressure=11446.1,
              alpha=8., mass=366238, cg=43.470, report_cl=.567,
              report=[.1454,-.78,-.074,.096], alpha_source="initial clean geometry sampling angle"),
    "A": dict(mach=98/SOUND_SL, altitude=0, temperature=288.15, dynamic_pressure=.5*1.225*98**2,
              alpha=12., mass=400086, cg=38.172, report_cl=.939,
              report=[-.1050,-.62,-.085,.118], alpha_source="initial clean geometry sampling angle"),
    "E": dict(mach=108.6/SOUND_SL, altitude=0, temperature=288.15, dynamic_pressure=.5*1.225*108.6**2,
              alpha=9., mass=254478, cg=39.540, report_cl=.691,
              report=[-.0147,-.62,-.092,.105], alpha_source="initial clean geometry sampling angle"),
}
VARIANTS = ("with-v-tail", "without-v-tail")


def configure(state, variant, alpha, beta, level, iterations, order, ranks):
    alpha, beta = round(alpha, 3), round(beta, 3)
    params = CONDITIONS[state]
    base = HERE / variant / level
    case = base / f"{state}-a{alpha:+.3f}-b{beta:+.3f}-o{order}"
    case.mkdir(parents=True, exist_ok=True)
    pressure = params["dynamic_pressure"] / (0.5 * GAMMA * params["mach"]**2)
    mesh = base / "fluid.su2"
    if not mesh.is_file():
        raise FileNotFoundError(mesh)
    params = dict(params, state=state, variant=variant, level=level, alpha=alpha, beta=beta,
                  su2_sideslip_deg=-beta, pressure=pressure, order=order, requested_iterations=iterations,
                  reference=REF,
                  weight_balance_cl=params["mass"]*GRAVITY/(params["dynamic_pressure"]*REF["area"]))
    (case / "condition.json").write_text(json.dumps(params, indent=2))
    cfg = {
        "SOLVER": "EULER", "MATH_PROBLEM": "DIRECT", "SYSTEM_MEASUREMENTS": "SI",
        "MACH_NUMBER": params["mach"], "AOA": alpha, "SIDESLIP_ANGLE": -beta,
        "FREESTREAM_PRESSURE": pressure, "FREESTREAM_TEMPERATURE": params["temperature"],
        "REF_ORIGIN_MOMENT_X": params["cg"], "REF_ORIGIN_MOMENT_Y": 0., "REF_ORIGIN_MOMENT_Z": 0.,
        "REF_LENGTH": REF["chord"], "REF_AREA": REF["area"], "REF_DIMENSIONALIZATION": "FREESTREAM_VEL_EQ_ONE",
        "MARKER_EULER": "( airframe )", "MARKER_FAR": "( farfield )",
        "MARKER_MONITORING": "( airframe )", "MARKER_PLOTTING": "( airframe )",
        "NUM_METHOD_GRAD": "WEIGHTED_LEAST_SQUARES", "CFL_NUMBER": 4,
        "CFL_ADAPT": "YES", "CFL_ADAPT_PARAM": "( 0.65, 1.12, 0.8, 14, 0.06, 10 )",
        "ITER": iterations, "CONV_NUM_METHOD_FLOW": "ROE", "MUSCL_FLOW": "YES" if order == 2 else "NO",
        "SLOPE_LIMITER_FLOW": "VENKATAKRISHNAN", "TIME_DISCRE_FLOW": "EULER_IMPLICIT",
        "LINEAR_SOLVER": "FGMRES", "LINEAR_SOLVER_PREC": "ILU", "LINEAR_SOLVER_ITER": 8,
        "LINEAR_SOLVER_ERROR": "1E-5", "MESH_FILENAME": "../fluid.su2", "MESH_FORMAT": "SU2",
        "CONV_FILENAME": "history", "RESTART_FILENAME": "restart.dat",
        "OUTPUT_FILES": "( RESTART )", "HISTORY_OUTPUT": "( ITER, RMS_RES, AERO_COEFF )",
        "SCREEN_OUTPUT": "( INNER_ITER, RMS_DENSITY, LIFT, DRAG, MOMENT_Y, MOMENT_Z )",
        "SCREEN_WRT_FREQ_INNER": 15, "CONV_RESIDUAL_MINVAL": -9,
    }
    if order == 2:
        warm = base / f"{state}-a{alpha:+.3f}-b{beta:+.3f}-o1" / "restart.dat"
        if not warm.is_file():
            raise FileNotFoundError(warm)
        cfg.update(RESTART_SOL="YES", SOLUTION_FILENAME=f"../{warm.parent.name}/restart.dat")
    (case / "case.cfg").write_text("".join(f"{key}= {value}\n" for key,value in cfg.items()))
    cmd = [str(SU2), "-t", "1", "case.cfg"]
    if ranks > 1:
        cmd = [shutil.which("mpiexec"), "-n", str(ranks), *cmd]
    return case, cmd


def solve(job):
    case, cmd = configure(*job)
    print(f"START {case.relative_to(HERE)}", flush=True)
    with (case / "solver.log").open("w", encoding="utf-8") as log:
        proc = subprocess.run(cmd, cwd=case, stdout=log, stderr=subprocess.STDOUT)
    (case / "exit.json").write_text(json.dumps(dict(exit_code=proc.returncode)))
    print(f"EXIT {proc.returncode} {case.relative_to(HERE)}", flush=True)
    return proc.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", choices=CONDITIONS)
    parser.add_argument("--level", default="coarse")
    parser.add_argument("--alpha", type=float)
    parser.add_argument("--step", type=float, default=1.)
    parser.add_argument("--iterations", type=int, default=250)
    parser.add_argument("--order", type=int, default=1, choices=(1,2))
    parser.add_argument("--ranks", type=int, default=2)
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--variant", choices=VARIANTS)
    parser.add_argument("--flow", choices=("center","alpha","beta","all"), default="all")
    args = parser.parse_args()
    alpha = CONDITIONS[args.state]["alpha"] if args.alpha is None else args.alpha
    step = args.step
    angles = {"center": [(alpha,0.)], "alpha": [(alpha-step,0.),(alpha+step,0.)],
              "beta": [(alpha,-step),(alpha,step)]}
    cases = sum(angles.values(), []) if args.flow == "all" else angles[args.flow]
    variants = (args.variant,) if args.variant else VARIANTS
    jobs = [(args.state, variant, a, b, args.level, args.iterations, args.order, args.ranks)
            for a,b in cases for variant in variants]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        statuses = list(pool.map(solve, jobs))
    raise SystemExit(int(any(statuses)))


if __name__ == "__main__":
    main()


