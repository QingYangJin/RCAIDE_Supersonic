"""Extend the same-condition mesh comparisons to the new equal-lift points."""
from pathlib import Path
import time
from batch import ROOT, solve
from reduce import read_case

COMPLETED = {"PASSED_WINDOW", "FAILED_WINDOW"}


def wait_for_finished(case):
    folder = ROOT / case
    while not (folder / "case.cfg").exists() or read_case(folder)["state"] not in COMPLETED:
        time.sleep(90)
    return folder


def main():
    shape = ROOT / "shape-clean-refined" / "airframe" / "refined" / "fluid.su2"
    for suffix, refine in (("24.3", "m350-a463-refined"), ("26", "m350-a550-refined")):
        source = wait_for_finished(f"cruise-h{suffix}-direct")
        initial = wait_for_finished(refine) / "restart.dat"
        if read_case(source)["state"] != "PASSED_WINDOW":
            print("HOLD: coarse direct point missed coefficient threshold", source.name, flush=True)
            continue
        solve(source.name + "-refined", source, {"ITER": "950"}, restart=initial, mesh=shape, ranks=4)


if __name__ == "__main__":
    main()
