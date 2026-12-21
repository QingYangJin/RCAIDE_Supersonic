"""Prepare the matched control perturbations for the low-speed CFD matrix."""
import subprocess
import sys

from batch import ROOT

SHAPES = (
    ("tail", 5., 5.), ("tail", -5., -5.),
    ("tail", 5., -5.), ("tail", -5., 5.),
    ("elevon", 5., 5.), ("elevon", -5., -5.),
    ("elevon", 5., -5.), ("elevon", -5., 5.),
)


if __name__ == "__main__":
    for family, right, left in SHAPES:
        name = f"shape-{family}-r{right:+g}-l{left:+g}"
        mesh = ROOT / name / "airframe" / "coarse" / "fluid.su2"
        if family == "tail":
            if max(abs(left), abs(right)) > 30:
                raise ValueError("V-tail deflection exceeds the per-side 30 degree limit")
            if (right, left) == (5., 5.):
                mesh = ROOT / "shape-tail-sym+5" / "airframe" / "coarse" / "fluid.su2"
        if mesh.is_file():
            print("REUSE", mesh, flush=True)
            continue
        print("PREPARE", name, flush=True)
        code = subprocess.run([sys.executable, "-B", "control_shapes.py", family,
                               str(right), str(left), "--mesh-only"], cwd=ROOT).returncode
        print("MESH RESULT", name, code, flush=True)
