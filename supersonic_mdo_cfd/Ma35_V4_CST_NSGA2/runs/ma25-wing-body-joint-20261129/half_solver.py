"""Run paired symmetric half-span CFD with the same flight condition."""
import argparse
import csv
import json
import re
import subprocess

import numpy as np
from joint import OUTPUT, activate, cfd


def solve(variant, alpha, level, iterations, ranks, order, cfl, flux):
    folder = activate(variant)
    folder = folder / level
    mesh = json.loads((folder / "mesh.json").read_text())
    assert mesh["symmetry_plane_y"] == 0 and not mesh["nonpositive_minSICN"]
    suffix = "" if flux == "ROE" else "-" + flux.lower()
    directory = folder / f"m3.5-a{alpha:+g}-m{order}-wing-body{suffix}"
    directory.mkdir(exist_ok=True)
    cfg_path = OUTPUT / variant / "fine" / f"m3.5-a{alpha:+g}-m1-wing-body" / "case.cfg"
    cfg = dict(tuple(map(str.strip, line.split("=", 1))) for line in cfg_path.read_text().splitlines() if "=" in line)
    cfg.update(REF_AREA="615.5", MARKER_SYM="( symmetry )", ITER=str(iterations),
               CFL_NUMBER=str(cfl), CONV_NUM_METHOD_FLOW=flux, CFL_ADAPT_PARAM=f"( 0.7, 1.12, 1.0, {14 if order == 1 else 8}, 0.05, 10 )")
    if order == 2:
        cfg.update(MUSCL_FLOW="YES", RESTART_SOL="YES",
                   SOLUTION_FILENAME=f"../m3.5-a{alpha:+g}-m1-wing-body{suffix}/restart.dat")
    (directory / "case.cfg").write_text("".join(f"{k}= {v}\n" for k, v in cfg.items()), encoding="ascii")
    command = [str(cfd.SU2), "-t", "2", "case.cfg"]
    if ranks > 1:
        command = [str(cfd.MPI), "-n", str(ranks), *command]
    with (directory / "solver.log").open("w", encoding="utf8") as log:
        p = subprocess.run(command, cwd=directory, stdout=log, stderr=subprocess.STDOUT)
    log = (directory / "solver.log").read_text(errors="replace")
    points = sum(map(int, re.findall(r"There (?:is|are)\s+(\d+)\s+non-physical", log, re.I)))
    result = dict(level=level, mach=3.5, alpha=alpha, order=order, ranks=ranks, threads=2,
                  cfl=cfl, solver="Euler", flux=flux, exit_code=p.returncode, nonphysical_points=points)
    history = directory / "history.csv"
    if history.is_file():
        with history.open(newline="") as stream:
            rows = [{key.strip(): float(val) for key, val in row.items()}
                    for row in csv.DictReader(stream, skipinitialspace=True)]
        if rows:
            result.update(iterations=len(rows), last_history=rows[-1],
                          last_50_span={key: float(np.ptp([row[key] for row in rows[-50:]]))
                                        for key in ("CL", "CD", "rms[Rho]")})
    (directory / "result.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    print(f"{variant} {level} alpha={alpha} order={order}: {p.returncode}", flush=True)
    p.check_returncode()


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("variant", choices=("baseline", "modified"))
    args.add_argument("alpha", type=float, choices=(2, 3, 4))
    args.add_argument("--level", default="half-param")
    args.add_argument("--iterations", default=200, type=int)
    args.add_argument("--ranks", default=2, type=int)
    args.add_argument("--order", default=1, type=int, choices=(1, 2))
    args.add_argument("--cfl", default=5., type=float)
    args.add_argument('--flux', default='ROE', choices=('ROE', 'AUSMPLUSUP2', 'HLLC'))
    a = args.parse_args()
    solve(a.variant, a.alpha, a.level, a.iterations, a.ranks, a.order, a.cfl, a.flux)


