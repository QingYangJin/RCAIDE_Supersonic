"""Build an economical tetrahedral mesh for direct design-space screening."""
import argparse
import json
import shutil
from unittest.mock import patch

from study import FORE, OLD, RUNS, SOURCE, ZERO, exp, geom, root
import mesh


def build(folder, source):
    target = folder / exp.VARIANT / "screen"
    target.mkdir(parents=True, exist_ok=True)
    if (target / "fluid.su2").exists():
        return
    # mesh.build still runs the watertight-skin and signed-volume checks.
    staging = folder / "screen-build"
    mesh.HERE, mesh.SOURCE = staging, source
    field = mesh.gmsh.model.mesh.field
    set_field, set_option = field.setNumber, mesh.gmsh.option.setNumber

    def coarsen(field_id, name, value):
        if name in ("VIn", "VOut"):
            value *= 1.60
        return set_field(field_id, name, value)

    def tune(name, value):
        if name == "General.NumThreads":
            value = 3
        if name == "Mesh.Optimize":
            value = 0
        if name == "Mesh.OptimizeThreshold":
            value = .03
        return set_option(name, value)

    with patch.object(field, "setNumber", side_effect=coarsen), \
         patch.object(mesh.gmsh.option, "setNumber", side_effect=tune):
        for tolerance in (.006, .003, .001, .00015, 0.):
            try:
                mesh.build(exp.VARIANT, "coarse", skin_decimation_error=tolerance)
                break
            except ValueError:
                if tolerance == 0.:
                    raise
    generated = staging / exp.VARIANT / "coarse"
    rec = json.loads((generated / "mesh.json").read_text())
    rec.update(level="screen", spacing_multiplier=1.6, optimize=False)
    (target / "mesh.json").write_text(json.dumps(rec, indent=2))
    for name in ("skin.json", "skin.stl", "fluid.su2"):
        shutil.move(generated / name, target / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("x", nargs=3, type=float)
    parser.add_argument("--zero-reference", action="store_true")
    args = parser.parse_args()
    x = tuple(args.x)
    folder = root(x, 0. if args.zero_reference else FORE)
    if x == OLD:
        source = SOURCE / "forebody-wing-incidence" / folder.name
    elif args.zero_reference and x == ZERO:
        source = SOURCE / "enlarged"
    else:
        if geom.build_design(FORE, *x)["status"] != "passed":
            raise ValueError(f"Geometry rejected at {x}")
        source = folder
    build(folder, source)


if __name__ == "__main__":
    main()

