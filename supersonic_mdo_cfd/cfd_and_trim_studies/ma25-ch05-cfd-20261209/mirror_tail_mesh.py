"""Reflect the validated differential tail mesh to match the opposite deflection."""
import json
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent


def reflect(source, destination):
    tetrahedra = []
    points = []
    with source.open(encoding="ascii") as src, destination.open("x", encoding="ascii", newline="\n") as dst:
        mode = None
        for line in src:
            if "=" in line:
                key = line.split("=", 1)[0].strip()
                mode = {"NELEM": "volume", "NPOIN": "nodes", "MARKER_ELEMS": "boundary"}.get(key)
                dst.write(line)
                continue
            fields = line.split()
            if mode in ("volume", "boundary"):
                if fields[0] != ("10" if mode == "volume" else "5"):
                    raise ValueError("Expected only linear tetrahedra and boundary triangles")
                fields[1], fields[2] = fields[2], fields[1]
                if mode == "volume":
                    tetrahedra.append([int(x) for x in fields[1:5]])
            elif mode == "nodes":
                fields[1] = format(-float(fields[1]), ".17g")
                points.append([float(x) for x in fields[:3]])
            else:
                raise ValueError(f"Unexpected SU2 record {line!r}")
            dst.write(" ".join(fields) + "\n")
    p = np.asarray(points)[np.asarray(tetrahedra)]
    edges = p[:, 1:, :] - p[:, :1, :]
    volumes = np.einsum("ij,ij->i", edges[:, 0], np.cross(edges[:, 1], edges[:, 2]))/6
    if np.any(volumes <= 0):
        raise ValueError("Unexpected nonpositive volume in reflected mesh")
    return dict(cells=len(tetrahedra), vertices=len(points), volume_m3=float(volumes.sum()),
                min_cell_volume_m3=float(volumes.min()))


if __name__ == "__main__":
    initial = ROOT / "shape-tail-r+5-l-5" / "airframe" / "coarse"
    out = ROOT / "shape-tail-r-5-l+5-reflection" / "airframe" / "coarse"
    out.mkdir(parents=True, exist_ok=False)
    result = reflect(initial / "fluid.su2", out / "fluid.su2")
    result.update(right_deg=-5, left_deg=5, reflected_y=True,
                  parent=str(initial / "fluid.su2"))
    (out / "mesh.json").write_text(json.dumps(result, indent=2), encoding="ascii")
    print(result)
