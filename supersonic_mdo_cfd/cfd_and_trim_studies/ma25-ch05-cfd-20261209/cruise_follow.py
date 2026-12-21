"""Calculate direct cruise points before assembling the derivative matrix."""
from concurrent.futures import ThreadPoolExecutor
import json
import time

from batch import ROOT, SOURCE, move_case, solve
from reduce import read_case, reduce_cruise

STARTERS = ("m350-a380", "m350-a463", "m350-a550", "m350-a630")
MASS = json.loads((ROOT.parent / "ma25-cg-static-recheck-20261207" /
                   "复算结果.json").read_text(encoding="utf-8-sig"))
AREA = 1200.
X_REF = 44.816
L_REF = 34.8472212710228


def wait_for_bracket():
    for _ in range(360):
        samples = [read_case(ROOT / name) for name in STARTERS]
        if any(row["state"] == "PASSED_WINDOW" for row in samples):
            targets = reduce_cruise(samples, MASS, allow_running=True)
            if all("alpha_deg" in target for target in targets):
                return targets
        time.sleep(15)
    raise RuntimeError("No bracketing cruise data at both heights")


def solve_at_lift(target):
    h = target["altitude_km"]
    alpha = target["alpha_deg"]
    pitch = MASS["thrust_moment_assumed_mnm"]
    q_area = (MASS["q_kpa"] if h == 24.3 else 18.4627) * AREA / 1000
    name = f"cruise-h{h:g}-direct"
    near = min(STARTERS[1:], key=lambda case: abs(read_case(ROOT/case)["alpha_deg"]-alpha))
    prior = ROOT / near
    restart = prior / "restart.dat"
    if not restart.is_file():
        folder = "M3.5-a+3.80" if h == 24.3 else "M3.5-a+5.00"
        restart = SOURCE / folder / "restart.dat"
    solve(name, prior, {"AOA": str(alpha), "ITER": "950"}, restart=restart, ranks=4)
    row = read_case(ROOT / name)
    if row["state"] != "PASSED_WINDOW":
        print("DIRECT CASE REQUIRES REVIEW", name, row["state"], flush=True)
        return None
    lift_residual = (row["CL"] - target["required_cl"]) * q_area * 1000
    cg = X_REF - (row["CMy"]*L_REF + pitch/q_area) / row["CFz"]
    residual_at_old_cg = q_area * (row["CMy"]*L_REF +
                                  (MASS["cg_trim_m"]-X_REF)*row["CFz"]) + pitch
    payload = dict(altitude_km=h, alpha_deg=alpha, lift_residual_kn=lift_residual,
                   residual_at_old_cg_mnm=residual_at_old_cg, cg_zero_pitch_m=cg,
                   assumed_propulsion_mnm=pitch, repeats_old_cg=MASS["cg_trim_m"],
                   capacity_interval_m=[MASS["cg_fore_m"], MASS["cg_aft_m"]],
                   state="DIRECT_LIFT_RESIDUAL_ONLY")
    (ROOT / name / "lift-pitch.json").write_text(json.dumps(payload, indent=2))
    print(payload, flush=True)
    if abs(lift_residual) > 20 or not MASS["cg_fore_m"] <= cg <= MASS["cg_aft_m"]:
        print("HOLD CRUISE DERIVATIVES", name, flush=True)
        return None
    return name


if __name__ == "__main__":
    targets = wait_for_bracket()
    with ThreadPoolExecutor(max_workers=2) as pool:
        bases = list(pool.map(solve_at_lift, targets))
    tasks = [(base, axis, sign, step) for base in bases if base
             for axis, step in (("alpha", .4), ("beta", 1.), ("mach", .025))
             for sign in (-1, 1)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda args: move_case(*args), tasks))
