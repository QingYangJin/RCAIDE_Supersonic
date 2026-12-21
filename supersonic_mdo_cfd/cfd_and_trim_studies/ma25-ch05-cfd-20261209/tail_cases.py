import argparse
import importlib.util
import json
from pathlib import Path
import sys

from batch import ROOT, solve

ORIGINAL = ROOT.parent / "ma25-tail-trim-drag-20261207"
SELECTED = ORIGINAL / "tail-plus-1deg-outer-washout"


def load_builder():
    sys.path.insert(0, str(ROOT.parent / "cst-stability-recalculation-20261129"))
    # Load the validated selected-candidate builder under its own module name.
    spec = importlib.util.spec_from_file_location("selected_builder", ORIGINAL / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.HERE = ROOT
    return module


def build_tail_case(angle):
    module = load_builder()
    selected = json.loads((SELECTED / "geometry.json").read_text())
    shape = f"shape-tail-sym{angle:+.0f}"
    target = ROOT / shape
    module.generate(shape, selected["wing_local_incidence_deg"],
                    dict(selected["tail"], tail_deflection=angle))
    module.mesh_only(shape, 3)
    return target / "airframe" / "coarse" / "fluid.su2"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("angles", type=float, nargs="+")
    inputs = parser.parse_args()
    for angle in inputs.angles:
        mesh = build_tail_case(angle)
        for base in ("m0288-a500", "m0319-a200"):
            solve(f"{base}-tail-sym{angle:+.0f}", ROOT / base, {}, mesh=mesh, ranks=3)
