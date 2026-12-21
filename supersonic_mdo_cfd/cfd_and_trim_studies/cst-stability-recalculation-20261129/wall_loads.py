"""Verify loads by independent wall-pressure integration in the body frame."""
import argparse
import json
import struct
from functools import lru_cache

import numpy as np
from scipy.spatial import cKDTree

from postprocess import HERE, REF, write_csv
from solve import GAMMA, VARIANTS


@lru_cache(maxsize=4)
def wall_triangles(path):
    with path.open(encoding="ascii") as stream:
        for line in stream:
            if line.strip() == "MARKER_TAG= airframe":
                count = int(next(stream).split("=")[1])
                triangles = np.array([np.fromstring(next(stream), sep=" ", dtype=int)[:4] for _ in range(count)])
                if np.any(triangles[:,0]!=5):
                    raise ValueError("Unexpected wall element type")
                return triangles[:,1:]
    raise ValueError(f"{path}: missing airframe marker")


@lru_cache(maxsize=2)
def region_tree(variant):
    path = HERE / variant / "tagged-source-surface.npz"
    with np.load(path) as data:
        points, triangles, regions = (data[key] for key in ("points", "triangles", "regions"))
    return cKDTree(points[triangles].mean(axis=1)), regions


def integrate(case, inputs):
    with (case / "restart.dat").open("rb") as binary:
        magic, fields, nodes, _, _ = struct.unpack("<5i", binary.read(20))
        labels = [binary.read(33).split(b"\0")[0].decode() for _ in range(fields)]
        expected = ["Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy"]
        if magic!=535532 or labels[3:]!=expected:
            raise ValueError((magic,labels))
        values = np.fromfile(binary, dtype="<f8", count=fields*nodes).reshape(nodes,fields)
    triangles = wall_triangles(case.parent / "fluid.su2")
    xyz = values[triangles,:3]
    normals = np.cross(xyz[:,1]-xyz[:,0],xyz[:,2]-xyz[:,0])/2.
    center = xyz.mean(axis=1)
    signed_volume = np.einsum("ij,ij->",center,normals)/3.
    if abs(signed_volume) < 1e-6:
        raise ValueError("Indeterminate wall orientation")
    pressure=(GAMMA-1)*(values[:,7]-.5*np.sum(values[:,4:7]**2,axis=1)/values[:,3])
    cp = 2*(pressure-1/(GAMMA*inputs["mach"]**2))
    # Linear pressure on each flat face: force integrates exactly.
    # The moment integrates the pressure times its lever arm, a quadratic polynomial.
    face_cp=cp[triangles]
    force = -np.sign(signed_volume)*normals*face_cp.mean(axis=1)[:,None]/REF["area"]
    lever = xyz-np.array([inputs["cg"],0,0])
    cp_lever = (np.einsum("ij,ijk->ik",face_cp,lever) +
                face_cp.sum(axis=1)[:,None]*lever.sum(axis=1))/12.
    moment = (-np.sign(signed_volume)/REF["area"])*np.cross(cp_lever,normals)
    moment *= np.array([-1/REF["span"],1/REF["chord"],-1/REF["span"]])
    keys = ["CFx", "CY", "CFz_up", "Cl", "Cm", "Cn"]
    arrays = np.column_stack([force,moment])
    tree, regions = region_tree(inputs["variant"])
    d, ids = tree.query(center)
    group = regions[ids]
    meta = {key: inputs[key] for key in ("state","alpha","beta","variant","level","order")}
    meta["path"] = str(case.relative_to(HERE))
    return [dict(meta, region=region, nearest_centroid_max_m=float(d[mask].max()),
                 **dict(zip(keys, arrays[mask].sum(axis=0))))
            for region,mask in [("total", np.full(len(group),True))]+[
                (str(region),group==region) for region in np.unique(group)]]



def lateral_slopes(rows):
    pairs = {}
    for row in rows:
        if row["beta"] != 0.:
            continue
        common = tuple(row[k] for k in ("state","variant","level","order","alpha","region"))
        pairs[common] = row
    index = {(r["state"],r["variant"],r["level"],r["order"],r["alpha"],r["region"],r["beta"]):r for r in rows}
    derivatives = []
    for key, center in pairs.items():
        minus = index.get((*key,-1.))
        plus = index.get((*key,1.))
        if minus is None or plus is None:
            continue
        correction = center["path"]
        reference = json.loads((HERE/correction/"condition.json").read_text())["cg"]
        slope = {column: (plus[column]-minus[column])/np.deg2rad(2.)
                 for column in ("CY", "Cl", "Cn")}
        slope["Cn_at_scaled_cg"] = slope["Cn"]+(reference*(90./73.-1.))/REF["span"]*slope["CY"]
        derivatives.append(dict(zip(("state","variant","level","order","alpha","region"),key),
                                **{f"{k}_beta":v for k,v in slope.items()}))
    return derivatives


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state",default="C")
    args=parser.parse_args()
    rows=[]
    for variant in VARIANTS:
        for cond in sorted((HERE/variant).glob("*/*/condition.json")):
            case, inputs = cond.parent, json.loads(cond.read_text())
            exitfile = case / "exit.json"
            if inputs["state"]==args.state and exitfile.is_file() and (
                json.loads(exitfile.read_text())["exit_code"]==0):
                rows.extend(integrate(case,inputs))
    write_csv("wall-pressure-"+args.state+".csv",rows)
    write_csv("wall-region-side-derivatives-"+args.state+".csv",lateral_slopes(rows))
    print(f"{len(rows)} wall load rows")


