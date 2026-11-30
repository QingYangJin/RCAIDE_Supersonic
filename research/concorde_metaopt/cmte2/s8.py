"""S8, the post-hoc verification stage (issue #18 pre-registration section 6.1).

S8 never changes a headline number: it re-evaluates already-chosen designs on other
lattices, measures solver determinism, and exports the final candidate geometries.
Every component is a frozen product, so the stage is fully reproducible from the S4
summary plus the sealed S2 queries; nothing here searches for a better design.
"""

from __future__ import annotations

import json
import math
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import geometry_export as geometry_export_mod
from research.concorde_metaopt.cmte1 import route_a as route_a1

from . import contract
from . import split as split_mod

SCHEMA = "cmte2.s8.v1"
S8_VERSION = "1.0.0"
STAGE = "S8"
TASK_SPLIT = "test"

LATTICE_MAIN = (20, 10)
LATTICE_SECOND = (28, 14)
LATTICE_CROSS = ((16, 8), (20, 10), (24, 12), (28, 14))

ARMS = (contract.ARM_CMTE, contract.ARM_COND_JT, contract.ARM_COND_MAML, contract.ARM_SOBOL)
N_TASKS = 24
N_RANDOM = 8
N_BOUNDARY = 8
N_CORNERS = 16
SPOT_CHECK_TASKS = 8

COMPONENT_FACTORS: Dict[str, Tuple[int, ...]] = dict(contract.S8_COMPONENTS)
MAX_FAILED_FRACTION = 0.01


class S8Error(RuntimeError):
    """Raised when S8 would deviate from its frozen component list."""


def requested_budget() -> int:
    """The frozen sum of the eight components; never a slice of a previous cap."""
    return int(sum(int(np.prod(values)) for values in COMPONENT_FACTORS.values()))


def component_budget(name: str) -> int:
    if name not in COMPONENT_FACTORS:
        raise S8Error("unknown S8 component %r" % (name,))
    return int(np.prod(COMPONENT_FACTORS[name]))


def _write_json(path: str, payload: Mapping[str, Any]) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    text = (
        json.dumps(_json_safe(dict(payload)), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        + "\n"
    )
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return _sha256(text)


def _json_safe(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.floating):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, np.integer):
        return int(value)
    return value


def _sha256(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_progress():
    def _progress(payload: Mapping[str, Any]) -> None:
        print("[S8] " + json.dumps(dict(payload), sort_keys=True), flush=True)

    return _progress

# ---------------------------------------------------------------------------
# design sources: everything S8 evaluates is already frozen elsewhere
# ---------------------------------------------------------------------------


def frozen_tasks(split: Mapping[str, Any], *, task_ids: Optional[Sequence[str]] = None) -> List[Any]:
    """The 24 sealed test tasks, in the frozen split order."""
    tasks = list(split.get("test") or ());
    if not tasks:
        raise S8Error("the split carries no test tasks");
    if len(tasks) != N_TASKS:
        raise S8Error("the frozen S8 matrix expects %d test tasks, got %d" % (N_TASKS, len(tasks)))
    for task in tasks:
        if not str(task.task_id).startswith("tst2_"):
            raise S8Error("S8 only touches sealed tst2_ conditions, got %r" % (task.task_id,))
    if task_ids is None:
        return tasks
    wanted = [str(value) for value in task_ids]
    table = {str(task.task_id): task for task in tasks}
    missing = [task_id for task_id in wanted if task_id not in table]
    if missing:
        raise S8Error("S8 was asked for conditions outside the sealed twenty-four: %s" % (missing,))
    return [table[task_id] for task_id in wanted]


def _best_design_of(payload: Mapping[str, Any], *, path: str = "") -> Dict[str, float]:
    """The design that produced the reported best_cl in one trajectory.

    S4 trajectories do not store a top-level best_design; the honest source of
    truth is the history row whose status is VALID and whose cl equals the report
    maximum. Reading it back this way re-derives the best instead of trusting a
    convenience field.
    """
    best_cl = payload.get("best_cl")
    if best_cl is None:
        raise S8Error("trajectory %s reports no best_cl" % (path,))
    best_cl = float(best_cl)
    candidate: Optional[Dict[str, float]] = None
    for row in payload.get("history") or ():
        if row.get("status") != "VALID":
            continue
        value = row.get("cl")
        if value is None:
            continue
        if abs(float(value) - best_cl) > 1e-12:
            continue
        candidate = {name: float(row["design"][name]) for name in contract.ACTIVE_DESIGN_VARIABLES}
        break
    if candidate is None:
        raise S8Error(
            "trajectory %s: no VALID history row reproduces best_cl=%r" % (path, best_cl)
        )
    return candidate

def arm_best_designs(s4_root_dir: str, tasks: Sequence[Any]) -> Dict[str, Dict[str, Dict[str, float]]]:
    """The S4 best design per (task, arm): five model seeds collapsed by taking the best."""
    table: Dict[str, Dict[str, Dict[str, float]]] = {}
    missing: List[str] = []
    directory = os.path.join(str(s4_root_dir), "trajectories")
    for task in tasks:
        per_arm: Dict[str, Dict[str, float]] = {}
        for arm in ARMS:
            best_payload: Optional[Mapping[str, Any]] = None
            best_value = -math.inf
            for seed in contract.MODEL_SEEDS:
                path = os.path.join(directory, "%s__%s__%d.json" % (task.task_id, arm, int(seed)))
                if not os.path.exists(path):
                    missing.append(path)
                    continue
                with open(path, "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                if str(payload.get("stage")) != "S4":
                    raise S8Error("trajectory %s is not an S4 trajectory" % (path,))
                value = payload.get("best_cl")
                if value is None or not math.isfinite(float(value)):
                    continue
                if float(value) > best_value:
                    best_value = float(value)
                    best_payload = payload
            if best_payload is None:
                continue
            per_arm[arm] = _best_design_of(best_payload, path=path)
        if len(per_arm) != len(ARMS):
            missing.append("arm bests for %s: %s" % (task.task_id, sorted(ARMS)))
        table[str(task.task_id)] = per_arm
    if missing:
        raise S8Error("S8 could not read %d frozen S4 artefacts, e.g. %s" % (len(missing), missing[0]))
    return table


def baseline_designs(
    tasks: Sequence[Any],
    arm_bests: Mapping[str, Mapping[str, Mapping[str, float]]],
    sealed_queries: Mapping[str, Sequence[Mapping[str, Any]]],
) -> Dict[str, List[Dict[str, Any]]]:
    """The three frozen reference designs per task: baseline, Sobol best, oracle.

    The baseline is the real 12-D baseline of the campaign (never the lower
    corner of the box), the Sobol entry is the best design the Sobol control arm
    actually bought in S4, and the oracle is the best already-paid sealed S2
    query.  All three are read-only: S8 re-solves them on another lattice, it
    never re-optimises them.
    """
    out: Dict[str, List[Dict[str, Any]]] = {}
    baseline_unit = route_a1.baseline_design_feature()
    baseline = design_from_unit(baseline_unit)
    for task in tasks:
        task_id = str(task.task_id)
        rows: List[Dict[str, Any]] = []
        rows.append({"kind": "BASELINE", "design": dict(baseline)})
        sobol_best = arm_bests[task_id].get(contract.ARM_SOBOL)
        if sobol_best is None:
            raise S8Error("task %s has no Sobol best to use as a reference" % (task_id,))
        rows.append({"kind": "SOBOL_BEST", "design": dict(sobol_best)})
        queries = list(sealed_queries.get(task_id) or ())
        if not queries:
            raise S8Error("task %s has no sealed S2 query to mine an oracle from" % (task_id,))
        oracle_row = None
        oracle_cl = -math.inf
        for row in queries:
            value = _valid_cl(row)
            if value is None:
                continue
            if value > oracle_cl:
                oracle_cl = value
                oracle_row = row
        if oracle_row is None:
            raise S8Error("task %s has no VALID sealed S2 query" % (task_id,))
        rows.append({"kind": "S2_ORACLE", "design": _design_of(oracle_row), "cl": oracle_cl})
        out[task_id] = rows
    return out

def random_boundary_designs(task: Any, *, seed: int, rng: Optional[np.random.Generator] = None) -> List[Dict[str, Any]]:
    """Eight uniform draws plus eight boundary-biased draws in the frozen box."""
    generator = rng if rng is not None else np.random.default_rng(int(seed))
    names = tuple(contract.ACTIVE_DESIGN_VARIABLES)
    out: List[Dict[str, Any]] = []
    for index in range(N_RANDOM):
        unit = generator.random(size=len(names))
        out.append({"kind": "RANDOM", "index": index, "unit": [float(value) for value in unit]})
    for index in range(N_BOUNDARY):
        unit = generator.random(size=len(names))
        # Push every other coordinate to the nearer bound so the draw sits on an edge.
        for position in range(len(names)):
            if position % 2 == 0:
                unit[position] = 0.0 if unit[position] < 0.5 else 1.0
        out.append({"kind": "BOUNDARY", "index": index, "unit": [float(value) for value in unit]})
    return out


def corner_designs(*, seed: int = contract.CMTE1_SPLIT_SEED) -> List[Dict[str, Any]]:
    """Sixteen corner/edge designs: all-low, all-high and the two-coordinate flips."""
    generator = np.random.default_rng(int(seed))
    dim = len(contract.ACTIVE_DESIGN_VARIABLES)
    units: List[List[float]] = [[0.0] * dim, [1.0] * dim]
    while len(units) < N_CORNERS:
        unit = [float(value) for value in generator.integers(0, 2, size=dim)]
        if unit not in units:
            units.append(unit)
    return [{"kind": "CORNER", "index": index, "unit": unit} for index, unit in enumerate(units)]


def design_from_unit(unit: Sequence[float]) -> Dict[str, float]:
    """Map a unit cube point onto the frozen 12-D design box (4 active variables)."""
    vector = np.asarray(unit, dtype=float).reshape(-1)
    if vector.size != len(contract.ACTIVE_DESIGN_VARIABLES):
        raise S8Error("expected %d unit coordinates, got %d" % (len(contract.ACTIVE_DESIGN_VARIABLES), vector.size))
    if np.any(vector < -1e-12) or np.any(vector > 1.0 + 1e-12):
        raise S8Error("unit coordinates must lie in [0, 1], got %s" % (vector.tolist(),))
    design = {}
    for position, name in enumerate(contract.ACTIVE_DESIGN_VARIABLES):
        lower, upper, _baseline = contract.DESIGN_BOUNDS[name]
        design[name] = float(lower + (upper - lower) * float(vector[position]))
    return design


# ---------------------------------------------------------------------------
# read-only loaders for the frozen S2 sealed queries and S4 best trajectories
# ---------------------------------------------------------------------------


def sealed_query_rows(s2_root_dir: str, task: Any) -> List[Dict[str, Any]]:
    """The already-paid S2 sealed query block of one test task."""
    path = os.path.join(str(s2_root_dir), "tasks", "%s.json" % (task.task_id,))
    if not os.path.exists(path):
        raise S8Error("missing sealed S2 block for %s: %s" % (task.task_id, path))
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if str(payload.get("stage")) != "S2":
        raise S8Error("sealed block %s is not an S2 artefact" % (path,))
    rows = list(payload.get("rows") or ())
    if not rows:
        raise S8Error("sealed block %s is empty" % (path,))
    return rows


def _design_of(row: Mapping[str, Any]) -> Dict[str, float]:
    design = row.get("design")
    if not isinstance(design, Mapping):
        raise S8Error("row carries no design mapping: %r" % (sorted(row),))
    return {name: float(design[name]) for name in contract.ACTIVE_DESIGN_VARIABLES}


def _valid_cl(row: Mapping[str, Any]) -> Optional[float]:
    if row.get("status") != "VALID":
        return None
    value = row.get("cl")
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


# ---------------------------------------------------------------------------
# the paid body: eight frozen components, each charged against the S8 cap
# ---------------------------------------------------------------------------


def _evaluate(
    evaluator: Any,
    ledger: Any,
    task: Any,
    design: Mapping[str, float],
    *,
    purpose: str,
    use_cache: bool = True,
) -> Dict[str, Any]:
    return evaluator.evaluate(
        design,
        alpha_deg=float(task.alpha_deg),
        fixed_spanwise_twist_deg=float(task.fixed_spanwise_twist_deg),
        task_id=task.task_id,
        purpose=purpose,
        ledger=ledger,
        stage=STAGE,
        use_cache=bool(use_cache),
    )


SPOT_CHECK_TASK_IDS = ("tst2_01", "tst2_02", "tst2_03", "tst2_09", "tst2_10", "tst2_11", "tst2_17", "tst2_18")


def spot_check_tasks(tasks: Sequence[Any]) -> List[Any]:
    """The eight frozen geometry spot-check conditions: three strata, all three represented."""
    table = {str(task.task_id): task for task in tasks}
    missing = [task_id for task_id in SPOT_CHECK_TASK_IDS if task_id not in table]
    if missing:
        raise S8Error("spot-check conditions are not sealed test tasks: %s" % (missing,))
    chosen = [table[task_id] for task_id in SPOT_CHECK_TASK_IDS]
    strata = {str(getattr(task, "stratum", "")) for task in chosen}
    if len(strata) < 3:
        raise S8Error("spot checks must touch all three strata, got %s" % (sorted(strata),))
    return chosen


def _lattice_key(lattice: Sequence[int]) -> Tuple[int, int]:
    return (int(lattice[0]), int(lattice[1]))


def _resume_key(component: str, task_id: str, label: str, lattice: Sequence[int]) -> str:
    return "%s|%s|%s|%dx%d" % (component, task_id, label, int(lattice[0]), int(lattice[1]))


def _load_progress(path: str) -> Dict[str, Dict[str, Any]]:
    done: Dict[str, Dict[str, Any]] = {}
    if not os.path.exists(path):
        return done
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            done[_resume_key(row["component"], row["task_id"], row["label"], _split_lattice(row["lattice"]))] = row
    return done


def _split_lattice(text: str) -> Tuple[int, int]:
    first, _, second = str(text).partition("x")
    return (int(first), int(second))


class _Writer:
    """Append-only progress writer: one JSON line per paid attempt, fsynced."""

    def __init__(self, path: str, *, resume: bool) -> None:
        self.path = str(path)
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self.done = _load_progress(self.path) if resume else {}
        mode = "a" if (resume and os.path.exists(self.path)) else "w"
        self.handle = open(self.path, mode, encoding="utf-8", newline="\n")

    def has(self, component: str, task_id: str, label: str, lattice: Sequence[int]) -> bool:
        return _resume_key(component, task_id, label, lattice) in self.done

    def get(self, component: str, task_id: str, label: str, lattice: Sequence[int]) -> Optional[Dict[str, Any]]:
        return self.done.get(_resume_key(component, task_id, label, lattice))

    def write(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        text = json.dumps(_json_safe(dict(row)), sort_keys=True, ensure_ascii=False, allow_nan=False)
        self.handle.write(text + "\n")
        self.handle.flush()
        os.fsync(self.handle.fileno())
        self.done[_resume_key(row["component"], row["task_id"], row["label"], _split_lattice(row["lattice"]))] = dict(row)
        return dict(row)

    def rows(self) -> List[Dict[str, Any]]:
        return [dict(value) for value in self.done.values()]

    def close(self) -> None:
        self.handle.close()


def _charge_geometry(ledger: Any, *, task_id: str, label: str) -> None:
    """One geometry export is one charged attempt, exactly as the pre-registration says."""
    ledger.reserve(STAGE, note="%s|geometry|%s" % (task_id, label))
    ledger.settle(
        stage=STAGE,
        record={"task_id": task_id, "purpose": "geometry_export", "label": label},
        counters={},
        outcome="VALID",
    )


def _translate_record(
    component: str, task: Any, label: str, lattice: Sequence[int], record: Mapping[str, Any]
) -> Dict[str, Any]:
    """One flat, self-describing row; the raw evaluator record stays in the ledger."""
    return {
        "component": component,
        "task_id": str(task.task_id),
        "task_stratum": getattr(task, "stratum", None),
        "label": str(label),
        "lattice": "%dx%d" % (int(lattice[0]), int(lattice[1])),
        "design": {name: float(record["design"][name]) for name in contract.ACTIVE_DESIGN_VARIABLES}
        if record.get("design")
        else None,
        "design_key": record.get("design_key"),
        "cl": record.get("cl"),
        "status": record.get("status"),
        "cached": bool(record.get("cached")),
        "purpose": record.get("purpose"),
        "diagnostics": record.get("diagnostics") or "",
        "sref_m2": record.get("sref_m2"),
        "dynamic_pressure_pa": record.get("dynamic_pressure_pa"),
        "lift_n": record.get("lift_n"),
    }


# ---------------------------------------------------------------------------
# the eight components, in the frozen order of the pre-registration table
# ---------------------------------------------------------------------------


def _run_arm_best_multi_lattice(
    tasks: Sequence[Any],
    best: Mapping[str, Mapping[str, Mapping[str, float]]],
    writers: Mapping[Tuple[int, int], _Writer],
    evaluators: Mapping[Tuple[int, int], Any],
    ledger: Any,
    *,
    progress=None,
) -> int:
    """24 x 4 x 2: every S4 arm-best re-solved on the production and the finer lattice."""
    charged = 0
    for task in tasks:
        for arm in ARMS:
            design = best[str(task.task_id)][arm]
            for lattice in (LATTICE_MAIN, LATTICE_SECOND):
                key = _lattice_key(lattice)
                writer = writers[key]
                if writer.has("ARM_BEST_MULTI_LATTICE", task.task_id, arm, lattice):
                    continue
                record = _evaluate(evaluators[key], ledger, task, design, purpose="verify_arm_best")
                writer.write(_translate_record("ARM_BEST_MULTI_LATTICE", task, arm, lattice, record))
                charged += 1
                _progress_note(progress, charged, task, "ARM_BEST_MULTI_LATTICE", arm, record)
    return charged


def _run_baseline_multi_lattice(
    tasks: Sequence[Any],
    references: Mapping[str, Sequence[Mapping[str, Any]]],
    writer: _Writer,
    evaluator: Any,
    ledger: Any,
    *,
    progress=None,
) -> int:
    """24 x 3: baseline, Sobol best and sealed oracle on the finer lattice."""
    charged = 0
    for task in tasks:
        for entry in references[str(task.task_id)]:
            label = str(entry["kind"])
            if writer.has("BASELINE_MULTI_LATTICE", task.task_id, label, LATTICE_SECOND):
                continue
            record = _evaluate(
                evaluator, ledger, task, entry["design"], purpose="verify_reference"
            )
            writer.write(
                _translate_record("BASELINE_MULTI_LATTICE", task, label, LATTICE_SECOND, record)
            )
            charged += 1
            _progress_note(progress, charged, task, "BASELINE_MULTI_LATTICE", label, record)
    return charged


def _run_random_boundary(
    tasks: Sequence[Any],
    writers: Mapping[Tuple[int, int], _Writer],
    evaluators: Mapping[Tuple[int, int], Any],
    ledger: Any,
    *,
    seed: int,
    progress=None,
) -> int:
    """24 x 16 x 2: eight uniform and eight boundary draws on both lattices."""
    charged = 0
    for task in tasks:
        draws = random_boundary_designs(task, seed=seed)
        for entry in draws:
            design = design_from_unit(entry["unit"])
            label = "%s_%02d" % (entry["kind"], int(entry["index"]))
            for lattice in (LATTICE_MAIN, LATTICE_SECOND):
                key = _lattice_key(lattice)
                writer = writers[key]
                if writer.has("RANDOM_BOUNDARY", task.task_id, label, lattice):
                    continue
                record = _evaluate(evaluators[key], ledger, task, design, purpose="verify_random")
                writer.write(_translate_record("RANDOM_BOUNDARY", task, label, lattice, record))
                charged += 1
                _progress_note(progress, charged, task, "RANDOM_BOUNDARY", label, record)
    return charged


def _run_boundary_corners(
    tasks: Sequence[Any],
    writer: _Writer,
    evaluator: Any,
    ledger: Any,
    *,
    seed: int,
    progress=None,
) -> int:
    """24 x 16: corner and edge designs, production lattice only."""
    charged = 0
    corners = corner_designs(seed=seed)
    for task in tasks:
        for entry in corners:
            label = "CORNER_%02d" % int(entry["index"])
            if writer.has("BOUNDARY_CORNERS", task.task_id, label, LATTICE_MAIN):
                continue
            design = design_from_unit(entry["unit"])
            record = _evaluate(evaluator, ledger, task, design, purpose="verify_corner")
            writer.write(_translate_record("BOUNDARY_CORNERS", task, label, LATTICE_MAIN, record))
            charged += 1
            _progress_note(progress, charged, task, "BOUNDARY_CORNERS", label, record)
    return charged


def _run_determinism_repeat(
    tasks: Sequence[Any],
    best: Mapping[str, Mapping[str, Mapping[str, float]]],
    writer: _Writer,
    evaluator: Any,
    ledger: Any,
    *,
    progress=None,
) -> int:
    """24 x 4 x 2: the arm-bests solved twice more, deliberately bypassing the cache."""
    charged = 0
    for task in tasks:
        for arm in ARMS:
            design = best[str(task.task_id)][arm]
            for repeat in (1, 2):
                label = "%s_R%d" % (arm, repeat)
                if writer.has("DETERMINISM_REPEAT", task.task_id, label, LATTICE_MAIN):
                    continue
                record = _evaluate(
                    evaluator,
                    ledger,
                    task,
                    design,
                    purpose="verify_determinism",
                    use_cache=False,
                )
                writer.write(_translate_record("DETERMINISM_REPEAT", task, label, LATTICE_MAIN, record))
                charged += 1
                _progress_note(progress, charged, task, "DETERMINISM_REPEAT", label, record)
    return charged


def _run_cross_lattice_extra(
    tasks: Sequence[Any],
    best: Mapping[str, Mapping[str, Mapping[str, float]]],
    references: Mapping[str, Sequence[Mapping[str, Any]]],
    writers: Mapping[Tuple[int, int], _Writer],
    evaluators: Mapping[Tuple[int, int], Any],
    ledger: Any,
    *,
    progress=None,
) -> int:
    """24 x 4 x 4: CMTE/JT/MAML bests plus the baseline over four lattices."""
    charged = 0
    for task in tasks:
        table = best[str(task.task_id)]
        baseline = next(
            entry["design"] for entry in references[str(task.task_id)] if entry["kind"] == "BASELINE"
        )
        designs = [
            (contract.ARM_CMTE, table[contract.ARM_CMTE]),
            (contract.ARM_COND_JT, table[contract.ARM_COND_JT]),
            (contract.ARM_COND_MAML, table[contract.ARM_COND_MAML]),
            ("BASELINE", baseline),
        ]
        for label, design in designs:
            for lattice in LATTICE_CROSS:
                key = _lattice_key(lattice)
                writer = writers[key]
                if writer.has("CROSS_LATTICE_EXTRA", task.task_id, label, lattice):
                    continue
                record = _evaluate(evaluators[key], ledger, task, design, purpose="verify_cross_lattice")
                writer.write(_translate_record("CROSS_LATTICE_EXTRA", task, label, lattice, record))
                charged += 1
                _progress_note(progress, charged, task, "CROSS_LATTICE_EXTRA", label, record)
    return charged


def _progress_note(
    progress, charged: int, task: Any, component: str, label: str, record: Mapping[str, Any]
) -> None:
    if progress is None:
        return
    progress(
        {
            "stage": STAGE,
            "component": component,
            "task_id": str(task.task_id),
            "label": str(label),
            "cl": record.get("cl"),
            "status": record.get("status"),
            "charged_in_component": int(charged),
        }
    )


def _export_one(
    task: Any,
    label: str,
    design: Mapping[str, float],
    ledger: Any,
    out_dir: str,
) -> Dict[str, Any]:
    """Export one .vsp3 and charge exactly one attempt for it."""
    directory = os.path.join(str(out_dir), str(task.task_id))
    basename = "%s__%s" % (task.task_id, label)
    _charge_geometry(ledger, task_id=str(task.task_id), label=label)
    payload = geometry_export_mod.export_design(
        dict(design),
        float(task.fixed_spanwise_twist_deg),
        directory=directory,
        basename=basename,
    )
    payload["task_id"] = str(task.task_id);
    payload["task_stratum"] = getattr(task, "stratum", None);
    payload["label"] = str(label);
    payload["stage"] = STAGE;
    return payload


def _run_final_candidate_geometry(
    tasks: Sequence[Any],
    best: Mapping[str, Mapping[str, Mapping[str, float]]],
    references: Mapping[str, Sequence[Mapping[str, Any]]],
    ledger: Any,
    out_dir: str,
    *,
    existing: Optional[Mapping[str, Mapping[str, Any]]] = None,
    progress=None,
) -> List[Dict[str, Any]]:
    """24 x 2: the CMTE final candidate and the campaign baseline, as geometry."""
    entries: List[Dict[str, Any]] = []
    done = dict(existing or {})
    os.makedirs(str(out_dir), exist_ok=True)
    for task in tasks:
        baseline = next(
            entry["design"] for entry in references[str(task.task_id)] if entry["kind"] == "BASELINE"
        )
        pairs = (
            ("CMTE_FINAL", best[str(task.task_id)][contract.ARM_CMTE]),
            ("BASELINE", baseline),
        )
        for label, design in pairs:
            key = "%s|%s" % (task.task_id, label)
            if key in done:
                entries.append(dict(done[key]))
                continue
            entry = _export_one(task, label, design, ledger, out_dir)
            done[key] = entry
            entries.append(entry)
            if progress is not None:
                progress(
                    {
                        "stage": STAGE,
                        "component": "FINAL_CANDIDATE_GEOMETRY",
                        "task_id": str(task.task_id),
                        "label": label,
                        "charged_in_component": len(entries),
                    }
                )
    return entries


def _run_spot_check_geometry(
    tasks: Sequence[Any],
    best: Mapping[str, Mapping[str, Mapping[str, float]]],
    ledger: Any,
    out_dir: str,
    *,
    existing: Optional[Mapping[str, Mapping[str, Any]]] = None,
    progress=None,
) -> List[Dict[str, Any]]:
    """8: one extra export per spot-check condition, the JT best, to widen coverage."""
    entries: List[Dict[str, Any]] = []
    done = dict(existing or {})
    os.makedirs(str(out_dir), exist_ok=True)
    for task in spot_check_tasks(tasks):
        design = best[str(task.task_id)][contract.ARM_COND_JT]
        key = "%s|COND_JT_FINAL" % (task.task_id,)
        if key in done:
            entries.append(dict(done[key]))
            continue
        entry = _export_one(task, "COND_JT_FINAL", design, ledger, out_dir)
        done[key] = entry
        entries.append(entry)
        if progress is not None:
            progress(
                {
                    "stage": STAGE,
                    "component": "SPOT_CHECK_GEOMETRY",
                    "task_id": str(task.task_id),
                    "label": "COND_JT_FINAL",
                    "charged_in_component": len(entries),
                }
            )
    return entries


# ---------------------------------------------------------------------------
# the stage driver
# ---------------------------------------------------------------------------


def _new_writer(root_dir: str, component: str, *, resume: bool) -> _Writer:
    path = os.path.join(str(root_dir), "rows_%s.jsonl" % component.lower())
    return _Writer(path, resume=resume)


def _stage_charged(ledger: Any) -> int:
    return int(ledger.per_stage_charged.get(STAGE, 0));


def run_s8(
    split: Mapping[str, Any],
    ledger: Any,
    root_dir: str,
    lattice_evaluators: Mapping[Tuple[int, int], Any],
    *,
    s4_root_dir: str,
    s2_root_dir: str,
    task_ids: Optional[Sequence[str]] = None,
    seed: int = contract.CMTE1_SPLIT_SEED,
    require_full_cap: bool = True,
    progress: Optional[Callable[[Mapping[str, Any]], None]] = None,
    resume: bool = True,
) -> Dict[str, Any]:
    """Run and account for the eight frozen S8 verification components."""
    cap = int(contract.STAGE_BUDGETS[STAGE]);
    if requested_budget() != cap:
        raise S8Error("S8 components sum to %d, frozen cap is %d" % (requested_budget(), cap));
    needed = set(LATTICE_CROSS);
    missing = sorted(needed - {_lattice_key(key) for key in lattice_evaluators});
    if missing:
        raise S8Error("no evaluator bound to lattice(s) %s" % (missing,));
    tasks = frozen_tasks(split, task_ids=task_ids);
    os.makedirs(str(root_dir), exist_ok=True);
    start_charged = _stage_charged(ledger);
    if start_charged > 0 and require_full_cap:
        raise S8Error(
            "%s already carries %d charged attempts; S8 must be bought once from zero"
            % (STAGE, start_charged)
        );

    best = arm_best_designs(s4_root_dir, tasks);
    sealed = {str(task.task_id): sealed_query_rows(s2_root_dir, task) for task in tasks};
    references = baseline_designs(tasks, best, sealed);

    writers = {
        "ARM_BEST_MULTI_LATTICE": _new_writer(root_dir, "ARM_BEST_MULTI_LATTICE", resume=resume),
        "BASELINE_MULTI_LATTICE": _new_writer(root_dir, "BASELINE_MULTI_LATTICE", resume=resume),
        "RANDOM_BOUNDARY": _new_writer(root_dir, "RANDOM_BOUNDARY", resume=resume),
        "BOUNDARY_CORNERS": _new_writer(root_dir, "BOUNDARY_CORNERS", resume=resume),
        "DETERMINISM_REPEAT": _new_writer(root_dir, "DETERMINISM_REPEAT", resume=resume),
        "CROSS_LATTICE_EXTRA": _new_writer(root_dir, "CROSS_LATTICE_EXTRA", resume=resume),
    }
    main_key = _lattice_key(LATTICE_MAIN);
    second_key = _lattice_key(LATTICE_SECOND);

    per_component: Dict[str, Dict[str, Any]] = {}

    def _record(name: str, charged: int) -> None:
        per_component[name] = {
            "requested": component_budget(name),
            "charged": int(charged),
            "rows": len(writers[name].rows()) if name in writers else None,
        }

    begin = _stage_charged(ledger)
    charged = _run_arm_best_multi_lattice(
        tasks, best, {main_key: writers["ARM_BEST_MULTI_LATTICE"], second_key: writers["ARM_BEST_MULTI_LATTICE"]},
        {main_key: lattice_evaluators[main_key], second_key: lattice_evaluators[second_key]},
        ledger, progress=progress,
    )
    _record("ARM_BEST_MULTI_LATTICE", _stage_charged(ledger) - begin)
    begin = _stage_charged(ledger)
    charged += _run_baseline_multi_lattice(
        tasks, references, writers["BASELINE_MULTI_LATTICE"],
        lattice_evaluators[second_key], ledger, progress=progress,
    )
    _record("BASELINE_MULTI_LATTICE", _stage_charged(ledger) - begin)
    begin = _stage_charged(ledger)
    charged += _run_random_boundary(
        tasks, {main_key: writers["RANDOM_BOUNDARY"], second_key: writers["RANDOM_BOUNDARY"]},
        {main_key: lattice_evaluators[main_key], second_key: lattice_evaluators[second_key]},
        ledger, seed=seed, progress=progress,
    )
    _record("RANDOM_BOUNDARY", _stage_charged(ledger) - begin)
    begin = _stage_charged(ledger)
    charged += _run_boundary_corners(
        tasks, writers["BOUNDARY_CORNERS"], lattice_evaluators[main_key],
        ledger, seed=seed, progress=progress,
    )
    _record("BOUNDARY_CORNERS", _stage_charged(ledger) - begin)
    begin = _stage_charged(ledger)
    charged += _run_determinism_repeat(
        tasks, best, writers["DETERMINISM_REPEAT"], lattice_evaluators[main_key],
        ledger, progress=progress,
    )
    _record("DETERMINISM_REPEAT", _stage_charged(ledger) - begin)
    begin = _stage_charged(ledger)
    charged += _run_cross_lattice_extra(
        tasks, best, references,
        {_lattice_key(lattice): writers["CROSS_LATTICE_EXTRA"] for lattice in LATTICE_CROSS},
        {_lattice_key(lattice): lattice_evaluators[_lattice_key(lattice)] for lattice in LATTICE_CROSS},
        ledger, progress=progress,
    )
    _record("CROSS_LATTICE_EXTRA", _stage_charged(ledger) - begin)

    geometry_dir = os.path.join(str(root_dir), "geometry");
    index_path = os.path.join(geometry_dir, "index.json");
    geometry_entries: List[Dict[str, Any]] = []
    if resume and os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as handle:
            geometry_entries = list(json.load(handle).get("entries") or ())
    existing = {"%s|%s" % (entry["task_id"], entry["label"]): entry for entry in geometry_entries}
    begin = _stage_charged(ledger)
    final_entries = _run_final_candidate_geometry(
        tasks, best, references, ledger, geometry_dir, existing=existing, progress=progress,
    )
    _record("FINAL_CANDIDATE_GEOMETRY", _stage_charged(ledger) - begin)
    begin = _stage_charged(ledger)
    spot_entries = _run_spot_check_geometry(
        tasks, best, ledger, geometry_dir, existing=existing, progress=progress,
    )
    _record("SPOT_CHECK_GEOMETRY", _stage_charged(ledger) - begin)
    geometry_entries = final_entries + spot_entries
    _write_json(
        index_path,
        {
            "schema": "cmte2.s8.geometry_index.v1",
            "stage": STAGE,
            "n_entries": len(geometry_entries),
            "entries": geometry_entries,
        },
    )

    rows_by_component = {name: writer.rows() for name, writer in writers.items()}
    for writer in writers.values():
        writer.close()

    charged = _stage_charged(ledger) - start_charged
    summary = {
        "schema": SCHEMA,
        "s8_version": S8_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "issue_number": int(contract.ISSUE_NUMBER),
        "stage": STAGE,
        "split": TASK_SPLIT,
        "task_ids": [str(task.task_id) for task in tasks],
        "n_tasks": len(tasks),
        "requested": requested_budget(),
        "charged": int(charged),
        "components": per_component,
        "component_factors": {name: list(value) for name, value in COMPONENT_FACTORS.items()},
        "lattices": {
            "main": list(LATTICE_MAIN),
            "second": list(LATTICE_SECOND),
            "cross": [list(value) for value in LATTICE_CROSS],
        },
        "design_sources": {
            "s4_root_dir": os.path.abspath(str(s4_root_dir)),
            "s2_root_dir": os.path.abspath(str(s2_root_dir)),
            "split_fingerprint": split_mod.split_fingerprint(split),
            "seed": int(seed),
        },
        "geometry": {
            "index_path": os.path.abspath(index_path),
            "n_entries": len(geometry_entries),
            "n_final": len(final_entries),
            "n_spot": len(spot_entries),
        },
        "row_files": {
            name: os.path.abspath(writer_path)
            for name, writer_path in {
                "ARM_BEST_MULTI_LATTICE": os.path.join(str(root_dir), "rows_arm_best_multi_lattice.jsonl"),
                "BASELINE_MULTI_LATTICE": os.path.join(str(root_dir), "rows_baseline_multi_lattice.jsonl"),
                "RANDOM_BOUNDARY": os.path.join(str(root_dir), "rows_random_boundary.jsonl"),
                "BOUNDARY_CORNERS": os.path.join(str(root_dir), "rows_boundary_corners.jsonl"),
                "DETERMINISM_REPEAT": os.path.join(str(root_dir), "rows_determinism_repeat.jsonl"),
                "CROSS_LATTICE_EXTRA": os.path.join(str(root_dir), "rows_cross_lattice_extra.jsonl"),
            }.items()
        },
        "ledger_consistency": ledger.assert_consistent(),
        "summary_of_rows": summarise_s8(rows_by_component, geometry_entries),
    }
    summary["integrity_problems"] = integrity_problems(summary);
    summary["summary_sha256"] = _write_json(os.path.join(str(root_dir), "s8_summary.json"), summary)
    if require_full_cap and int(charged) != cap:
        raise S8Error("%s charged %d, frozen cap is %d" % (STAGE, charged, cap));
    return summary


# ---------------------------------------------------------------------------
# summarising and analysing the verification evidence
# ---------------------------------------------------------------------------


def _cl_of(row: Mapping[str, Any]) -> Optional[float]:
    value = row.get("cl");
    if value is None or row.get("status") != "VALID":
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _spread(values: Sequence[float]) -> Optional[Dict[str, Any]]:
    clean = [float(value) for value in values if value is not None and math.isfinite(float(value))];
    if not clean:
        return None
    return {
        "n": len(clean),
        "min": min(clean),
        "max": max(clean),
        "mean": float(sum(clean) / len(clean)),
        "range": float(max(clean) - min(clean)),
    }


def summarise_s8(
    rows_by_component: Mapping[str, Sequence[Mapping[str, Any]]],
    geometry_entries: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Deterministic, descriptive only: no p-values, no verdicts."""
    out: Dict[str, Any] = {"components": {}, "lattice_consistency": {}, "determinism": {}}
    for name, rows in rows_by_component.items():
        valid = [row for row in rows if _cl_of(row) is not None]
        out["components"][name] = {
            "n_rows": len(rows),
            "n_valid": len(valid),
            "n_failed": len(rows) - len(valid),
            "failed_fraction": (float(len(rows) - len(valid)) / len(rows)) if rows else 0.0,
            "cl": _spread([_cl_of(row) for row in valid]),
        }

    # the same design solved on two lattices: the difference is discretisation, not physics
    pairs: Dict[str, Dict[str, Dict[str, float]]] = {}
    for rows in rows_by_component.values():
        for row in rows:
            value = _cl_of(row)
            if value is None:
                continue
            key = "%s|%s|%s" % (row["component"], row["task_id"], row["label"])
            pairs.setdefault(key, {})[str(row["lattice"])] = value
    deltas: List[float] = []
    main = "%dx%d" % LATTICE_MAIN
    second = "%dx%d" % LATTICE_SECOND
    for value in pairs.values():
        if main in value and second in value:
            deltas.append(float(value[second]) - float(value[main]))
    out["lattice_consistency"] = {
        "main_lattice": main,
        "second_lattice": second,
        "n_pairs": len(deltas),
        "delta_second_minus_main": _spread(deltas),
    }

    # the same design solved twice: identical cl means the solver path is deterministic
    by_design: Dict[str, Dict[str, List[float]]] = {}
    for row in rows_by_component.get("DETERMINISM_REPEAT") or ():
        value = _cl_of(row)
        if value is None:
            continue
        key = "%s|%s" % (row["task_id"], row["design_key"])
        by_design.setdefault(key, {}).setdefault(str(row["label"]), []).append(value)
    worst = 0.0;
    n_repeat_pairs = 0
    for values in by_design.values():
        labels = sorted(values)
        if len(labels) < 2:
            continue
        flat = [value for label in labels for value in values[label]]
        n_repeat_pairs += 1
        worst = max(worst, max(flat) - min(flat))
    out["determinism"] = {
        "n_designs": n_repeat_pairs,
        "max_abs_cl_deviation": float(worst),
        "deterministic": bool(worst <= 1e-12),
    }

    # boundary vs random: an untuned library should not quietly prefer a corner
    for name in ("RANDOM_BOUNDARY", "BOUNDARY_CORNERS"):
        by_kind: Dict[str, List[float]] = {}
        for row in rows_by_component.get(name) or ():
            value = _cl_of(row)
            if value is None:
                continue
            label = str(row["label"])
            kind = "BOUNDARY" if label.startswith("BOUNDARY") else ("CORNER" if label.startswith("CORNER") else "RANDOM")
            by_kind.setdefault(kind, []).append(value)
        out["components"].setdefault(name, {})["by_kind"] = {
            kind: _spread(values) for kind, values in sorted(by_kind.items())
        }

    # geometry: the exported files must hold the reference area and span
    checks = [entry.get("checks") or {} for entry in geometry_entries]
    area = [float(check["sref_rel_diff"]) for check in checks if check.get("sref_rel_diff") is not None]
    span = [float(check["bref_rel_diff"]) for check in checks if check.get("bref_rel_diff") is not None]
    out["geometry"] = {
        "n_entries": len(geometry_entries),
        "n_with_checks": len(area),
        "worst_sref_rel_diff": max(area) if area else None,
        "worst_bref_rel_diff": max(span) if span else None,
        "all_within_tolerance": bool(
            area
            and span
            and max(area) <= geometry_export_mod.AREA_RTOL
            and max(span) <= geometry_export_mod.SPAN_RTOL
        ),
    }
    return out


def integrity_problems(summary: Mapping[str, Any]) -> List[str]:
    """Every frozen promise S8 can check about itself."""
    problems: List[str] = []
    consistency = summary.get("ledger_consistency") or {}
    if consistency.get("problems"):
        problems.extend(str(value) for value in consistency["problems"])
    if int(summary.get("charged", -1)) != requested_budget():
        problems.append("S8 charged %r, the pre-registration fixes %d" % (summary.get("charged"), requested_budget()))
    if int(summary.get("n_tasks", -1)) != N_TASKS:
        problems.append("S8 touched %r conditions, the frozen matrix needs %d" % (summary.get("n_tasks"), N_TASKS))
    components = summary.get("components") or {}
    for name, payload in components.items():
        if int(payload.get("charged", -1)) != int(component_budget(name)):
            problems.append("%s charged %r, frozen component size %d" % (name, payload.get("charged"), component_budget(name)))
    failed = 0.0
    total = 0
    for name in components:
        payload = (summary.get("summary_of_rows") or {}).get("components", {}).get(name) or {}
        total += int(payload.get("n_rows", 0))
        failed += int(payload.get("n_failed", 0))
    if total and (float(failed) / total) > MAX_FAILED_FRACTION:
        problems.append("S8 lost %d of %d attempts (%.4f > %.4f)" % (failed, total, float(failed) / total, MAX_FAILED_FRACTION))
    return problems


def analyse_s8(
    root_dir: str,
    summary: Optional[Mapping[str, Any]] = None,
    *,
    output: Optional[str] = None,
) -> Dict[str, Any]:
    """Re-read the paid S8 evidence and state what it verifies and what it does not.

    S8 is a verification stage, not a decision stage: the S4/S6 verdicts were frozen
    before it ran, and nothing here may reopen them.  The analysis therefore reports
    only the checks it can make, and explicitly says so.
    """
    if summary is None:
        path = os.path.join(str(root_dir), "s8_summary.json")
        with open(path, "r", encoding="utf-8") as handle:
            summary = json.load(handle)
    payload = summary.get("summary_of_rows") or {}
    determinism = payload.get("determinism") or {}
    geometry = payload.get("geometry") or {}
    lattice = payload.get("lattice_consistency") or {}
    # Re-derive rather than trust: a stored list could be stale or edited after the
    # fact, and the analysis is the artefact a reviewer reads.
    problems = integrity_problems(summary)
    recorded = list(summary.get("integrity_problems") or ())
    for value in recorded:
        if value not in problems:
            problems.append(value)
    checks = {
        "deterministic_solver": bool(determinism.get("deterministic")),
        "geometry_within_tolerance": bool(geometry.get("all_within_tolerance")),
        "two_lattice_evidence": bool(int(lattice.get("n_pairs") or 0) > 0),
        "budget_exact": int(summary.get("charged", -1)) == requested_budget(),
    }
    report = {
        "schema": "cmte2.s8_analysis.v1",
        "stage": STAGE,
        "checks": checks,
        "integrity_problems": problems,
        "all_checks_passed": bool(problems) is False and all(checks.values()),
        "determinism": determinism,
        "lattice_consistency": lattice,
        "geometry": geometry,
        "decision_scope": (
            "S8 does not change or re-derive the S4/S6 conclusion: the verdict was frozen "
            "before this stage ran and this analysis is verification evidence only."
        ),
        "summary_sha256": summary.get("summary_sha256"),
    }
    path = output or os.path.join(str(root_dir), "s8_analysis.json")
    report["analysis_sha256"] = _write_json(path, report)
    return report
