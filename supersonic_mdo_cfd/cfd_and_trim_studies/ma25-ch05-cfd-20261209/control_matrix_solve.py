"""Run the low-speed control increments on the meshes prepared for the chapter."""
import time
from batch import ROOT, solve

SHAPES = {
    "tail-r+5-l-5": "shape-tail-r+5-l-5",
    "tail-r-5-l+5": "shape-tail-r-5-l+5-reflection",
    "tail-r-5-l-5": "shape-tail-r-5-l-5-serial",
    **{f"elevon-r{r:+g}-l{l:+g}": f"shape-elevon-r{r:+g}-l{l:+g}"
       for r, l in ((5, 5), (-5, -5), (5, -5), (-5, 5))},
}


if __name__ == "__main__":
    for base in ("m0288-a500", "m0319-a200"):
        for label, shape in SHAPES.items():
            case = f"{base}-{label}"
            folder = ROOT / shape / "airframe" / "coarse"
            mesh = folder / "fluid.su2"
            for _ in range(20):
                if (folder / "mesh.json").is_file() and mesh.is_file():
                    break
                time.sleep(30)
            else:
                print("HOLD: validated mesh unavailable", case, flush=True)
                continue
            if not (ROOT / case).exists():
                solve(case, ROOT / base, {"ITER": "1000"}, mesh=mesh, ranks=3)
