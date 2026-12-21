"""Run the clean comparison for the zero-incidence ground-effect pilot."""
from batch import ROOT, solve

if __name__ == "__main__":
    raise SystemExit(solve("m0288-ground-free-p0", ROOT / "m0288-a500",
                           {"AOA": "0", "ITER": "1000", "CFL_NUMBER": "1.0"},
                           ranks=3))
