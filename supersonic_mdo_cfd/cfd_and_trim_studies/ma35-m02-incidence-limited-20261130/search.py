"""Fit and search bounded cruise and low-speed response surfaces."""
import csv
import json
import sys

import numpy as np
from scipy.integrate import simpson

from study import (HERE, SOURCE, RUNS, FORE, HIGH, LOW, OLD, ZERO, OBJECTIVES, VARIABLES,
                   BOUNDS, exp, root)

FIELDS = ("forebody_deg", *VARIABLES)
CRUISE = HERE.parent / "ma35-cst-exposed-wing-20261129"
ALPHA = np.array(HIGH)
LOW_A = np.array(LOW)
CUTOFF_NOMINAL = 351238 * 9.80665 / (18462.7 * exp.SREF)
CUTOFF_HEAVY = 366238 * 9.80665 / (18462.7 * exp.SREF)


def load_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def valid_cases(level="coarse"):
    for path in RUNS.glob(f"*/with-v-tail/{level}/*/result.json"):
        row = json.loads(path.read_text())
        if not row["stable"]:
            continue
        folder = path.parents[3]
        geometry = folder / "geometry.json"
        if geometry.is_file():
            x = tuple(json.loads(geometry.read_text())[k] for k in FIELDS)
        elif folder == root(OLD):
            x = (FORE, *OLD)
        elif folder == root(ZERO, 0.):
            x = (0., *ZERO)
        else:
            continue
        yield x, row


def old_cruise():
    files = [CRUISE/"forebody-wing-incidence"/"aerodynamics.csv",
             CRUISE/"baseline-aerodynamic-analysis-20261130"/"polar.csv"]
    for path in files:
        for row in load_csv(path):
            if row["force_stable"] == "True" and float(row["delta_deg"]) == 0:
                yield tuple(float(row[k]) for k in FIELDS), row


def cruise_data():
    records = {}
    for x, row in [*old_cruise(), *valid_cases()]:
        if float(row.get("mach", 3.5)) != 3.5:
            continue
        a = float(row["alpha_deg"])
        records[(*x,a)] = (float(row["cl"]), float(row["cd_p"]))
    return np.array(list(records)), np.array(list(records.values()))


def features(x):
    f, i, t1, t2, a = np.asarray(x).T
    # Independent twist terms and a small quadratic term let the data
    # distinguish section incidence from uniform wing rotation.
    z = (a-4.) / 3.
    i, t1, t2 = i/3., t1/3., t2/3.
    p = i + .49*t1 + .19*t2
    return np.column_stack([np.ones_like(p), z, z*z, z*z*z, f, f*z, f*f, i,
                            t1, t2, p*z, p*p, f*p, t1*t1, t2*t2, t1*t2])


def fit_cruise(x, xy):
    reg = np.diag([0,0,.001,.003,.003,.008,.008,.001,
                   .004,.004,.002,.003,.01,.035,.035,.035])
    phi = features(x)
    return np.linalg.solve(phi.T @ phi + reg, phi.T @ xy)


def cross_validate(x, xy):
    errors = []
    for shape in np.unique(x[:, :4], axis=0):
        mask = np.all(x[:, :4] == shape, axis=1)
        pred = features(x[mask]) @ fit_cruise(x[~mask], xy[~mask])
        for a, expected, estimate in zip(x[mask,4], xy[mask], pred):
            if not 3 <= a <= 5:
                continue
            errors.append([*(estimate-expected), estimate[0]/estimate[1] - expected[0]/expected[1]])
    err = np.asarray(errors)
    return dict(points=len(err), mae=np.mean(abs(err),axis=0).tolist(),
                max_abs=np.max(abs(err),axis=0).tolist())


def low_data():
    vlm = {tuple(row["design"]): np.array(row["cl"])
           for row in json.loads((HERE/"vlm.json").read_text()) if row["grid"] == [30,10]}
    base = vlm[(FORE,*ZERO)]
    sensitivity = np.array([vlm[(FORE,*(np.eye(3)[i]))]-base for i in range(3)])
    polar = {}
    for x, row in valid_cases():
        if row["mach"] == .2 and row["alpha_deg"] in LOW:
            polar.setdefault(x, {})[row["alpha_deg"]] = row["cl"]
    anchor = {x: np.array([rows[a] for a in LOW]) for x, rows in polar.items() if len(rows) == len(LOW)}
    r0, r1 = (0.,*ZERO), (FORE,*OLD)
    if r0 not in anchor or r1 not in anchor:
        return None
    scale = (anchor[r1]-anchor[r0])/(vlm[r1]-vlm[r0])
    zero = anchor.get((FORE,*ZERO), anchor[r0] + scale*(base-vlm[r0]))
    return zero, scale, sensitivity, anchor


def objective_means(high, low):
    ld = high[...,0]/high[...,1]
    return np.column_stack((simpson(ld,x=ALPHA,axis=-1)/2,
                            simpson(high[...,0],x=ALPHA,axis=-1)/2,
                            simpson(low,x=LOW_A,axis=-1)/7))


def direct_table(level):
    polars = {}
    for x, row in valid_cases(level):
        polars.setdefault(x, {})[row["mach"],row["alpha_deg"]] = row
    combos = [(m,a) for m, seq in ((3.5,HIGH),(.2,LOW)) for a in seq]
    result = []
    for x, polar in polars.items():
        if x[0] != FORE or not all(lo <= v <= hi for (lo,hi),v in zip(BOUNDS,x[1:])):
            continue
        if not all(k in polar for k in combos):
            continue
        high = np.array([[polar[3.5,a][key] for key in ("cl","cd_p")] for a in HIGH])
        low = np.array([polar[.2,a]["cl"] for a in LOW])
        value = objective_means(high[None,...],low[None,...])[0]
        result.append(dict(zip(FIELDS,x)) | dict(zip(OBJECTIVES,value)))
    if result:
        front = nondominated(np.array([[r[k] for k in OBJECTIVES] for r in result]))
        for j,row in enumerate(result):
            row["pareto"] = j in front
    return result


def nondominated(score):
    # Sorting by the first objective permits a prefix maximum for the last.
    order = np.lexsort((-score[:,2],-score[:,1],-score[:,0]))
    rank = np.searchsorted(np.unique(-score[:,1]),-score[:,1])+1
    tree = np.full(len(score)+1, -np.inf)
    output = []
    for i in order:
        loc = rank[i]
        best = -np.inf
        while loc > 0:
            best = max(best, tree[loc])
            loc -= loc & -loc
        if best < score[i,2]:
            output.append(i)
            loc = rank[i]
            while loc < len(tree):
                tree[loc] = max(tree[loc], score[i,2])
                loc += loc & -loc
    return np.array(output)


def main():
    refit = "--refit" in sys.argv[1:]
    x, xy = cruise_data()
    model = fit_cruise(x,xy)
    err = cross_validate(x,xy)
    for level in ("coarse","screen"):
        write_csv(HERE/f"direct-{level}.csv",direct_table(level))
    low_fit = low_data()
    if low_fit is None:
        print("Awaiting converged low-speed anchor pair")
        return
    lo_zero, lo_scale, lo_grad, anchors = low_fit
    steps = .1
    coords = [np.round(np.arange(lo,hi+steps/2,steps),2) for lo,hi in BOUNDS]
    sweep = np.array(np.meshgrid(*coords,indexing="ij")).reshape(3,-1).T
    points = np.column_stack([np.full(len(sweep),FORE),sweep])
    high = (features(np.column_stack([np.repeat(points,3,axis=0),np.tile(ALPHA,len(points))]))
             @ model).reshape(-1,3,2)
    low = lo_zero + lo_scale*(sweep @ lo_grad)
    if refit:
        # Keep the two-anchor VLM gradients as a prior. Fit measured deviations
        # using the new matched-grid whole-aircraft calculations.
        shape = np.array([point[1:] for point in anchors if point[0] == FORE and point[1:] != ZERO])
        known = np.array([v for point, v in anchors.items() if point[0] == FORE and point[1:] != ZERO])
        extra = np.diag((2., 4., 4.))
        if len(shape):
            corrections = known - (lo_zero + lo_scale*(shape @ lo_grad))
            coefficients = np.linalg.solve(shape.T @ shape + extra, shape.T @ corrections)
            low += sweep @ coefficients
    scores = objective_means(high,low)
    plausible = np.all(high[...,1] > 0, axis=1) & np.all(np.isfinite(scores),axis=1)
    keep = np.flatnonzero(plausible)
    front_ids = keep[nondominated(scores[keep])]
    rows = [dict(zip(FIELDS,points[j])) | dict(zip(OBJECTIVES,scores[j]))
            | dict(min_cruise_cl=high[j,:,0].min(), min_cruise_ld_p=(high[j,:,0]/high[j,:,1]).min(),
                   low_cl_at_10=low[j,-1]) for j in front_ids]
    write_csv(HERE/("updated-pareto.csv" if refit else "predicted-pareto.csv"),rows)
    spread = np.ptp(scores[front_ids],axis=0)
    best = np.max(scores[front_ids],axis=0)
    distances = np.linalg.norm((best-scores[front_ids])/spread,axis=1)
    selected = {"max_cruise_ld_p":front_ids[np.argmax(scores[front_ids,0])],
                "max_cruise_cl":front_ids[np.argmax(scores[front_ids,1])],
                "max_low_cl":front_ids[np.argmax(scores[front_ids,2])],
                "balanced":front_ids[np.argmin(distances)]}
    records = {}
    for label, j in selected.items():
        records[label] = dict(design=points[j].tolist(), objectives=scores[j].tolist(),
                              high=high[j].tolist(), low=low[j].tolist())
    info = dict(high_training_points=len(x), high_training_designs=len(np.unique(x[:,:4],axis=0)),
                leave_one_design_out=err, low_scale=lo_scale.tolist(),
                low_anchors=[{"design":k,"cl":v.tolist()} for k,v in anchors.items()],
                searched=len(points), front=len(front_ids), candidates=records)
    (HERE/("updated-search.json" if refit else "search-summary.json")).write_text(json.dumps(info,indent=2))
    print(json.dumps(info,indent=2))

if __name__ == "__main__":
    main()

