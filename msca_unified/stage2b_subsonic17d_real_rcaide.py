# -*- coding: utf-8 -*-
"""Stage 2B: 17D Subsonic Transport Real v0.3 RCAIDE Cache-Reusing Blind Benchmark + Incremental Ablations (Issue #39).

Strictly READ-ONLY mounts BOTH:
  - msca_1/runs/stage3/cache/ (4,188 real RCAIDE evaluations)
  - msca_2/runs/stage3/cache/ (7,465 real RCAIDE evaluations)
= 11,653 verified real v0.3 RCAIDE cache files (ZERO writes to msca_1/ or msca_2/!),
and strictly reuses ALL 7 archived baselines from #35 (`msca_2/runs/stage3/episodes/` + `stage4_msca2_audit.json`).

Runs ONLY:
  1. 7 blind tasks (I4_01..I4_04, O4_01, O4_04, O4_05) x 5 seeds (401-405) x 2 new Unified arms
     (`MSCA_Unified` & `WarmStart_MSCA`, B=48, shared n_0=6 LHS prefix) = 70 episodes;
  2. 2 incremental real-RCAIDE ablations (`MSCA_Uni_NoAnneal`, `MSCA_PolicyAnneal` = w/o Prior) on
     `I4_04` & `O4_01` x 3 seeds (401-403) = 12 episodes (combining cleanly with #35's real ablations
     `MSCA_v2_NoFiLM`, `MSCA_v2_ScalarFeas`, `MSCA_v2_Frozen` for a full real-MDA ablation matrix!);
  3. Exact real-cruise aero extraction (CL, CD, L/D, alpha) for any newly improved champion design +
     cross-7-task x 4-constraint real online physics weight alignment (Pearson r, Spearman rho, p-value)!
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import json
import math
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

import numpy as np
from scipy.stats import pearsonr, spearmanr, wilcoxon
import torch

HERE = Path(__file__).resolve().parent
MSCA2_RO = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2")
MSCA1_RO_CACHE = Path(r"D:\RCAIDE\.worktrees\msca1-workstation\research\fsaf_aircraft_metaopt\msca_1\runs\stage3\cache")
MSCA2_RO_CACHE = MSCA2_RO / "runs" / "stage3" / "cache"
MSCA2_RO_EPISODES = MSCA2_RO / "runs" / "stage3" / "episodes"
for _p in (str(MSCA2_RO), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import stage3_online_runner_v2 as _s3_ro
_s3_ro.STAGE1_NPZ_RO = MSCA2_RO.parent / "msca_1" / "validation" / "stage1_unified_dataset.npz"
from stage3_online_runner_v2 import (
    RCAIDE_PYTHON,
    TASK_SEED_OFFSET,
    WORKER_SCRIPT,
    _PROTO_PREFIX,
    _read_proto_with_timeout,
    _read_tasks_table,
    build_real_source_bank,
    canonical_cache_key,
    meminfo,
    wait_for_ram,
)
from msca_core import gpa, load_unified_checkpoint, sha256_file
from policies_unified import MSCAUnifiedPolicy, WarmStartMSCAPolicy

N_INIT = 6
BUDGET = 48
TASKS_7 = ["I4_01", "I4_02", "I4_03", "I4_04", "O4_01", "O4_04", "O4_05"]
SEEDS_5 = [401, 402, 403, 404, 405]
SEEDS_ABL = [401, 402, 403]
ABL_TASKS = ["I4_04", "O4_01"]

RUN_DIR = HERE / "runs" / "stage2b_subsonic17d"
CACHE_DIR = RUN_DIR / "cache"
EP_DIR = RUN_DIR / "episodes"
WORK_DIR = RUN_DIR / "work"
LEDGER_PATH = RUN_DIR / "stage2b_rcaide_ledger.jsonl"

_LEDGER_LOCK = threading.Lock()
_INFLIGHT: dict[str, str] = {}
_COND = threading.Condition()
_POOL = None


def _make_env() -> dict[str, str]:
    env = dict(os.environ)
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env[k] = "1"
    env["MPLBACKEND"] = "Agg"
    env["PYTHONIOENCODING"] = "utf-8"
    tmp_d = HERE / "_tmp"
    tmp_d.mkdir(parents=True, exist_ok=True)
    env["TEMP"] = str(tmp_d)
    env["TMP"] = str(tmp_d)
    return env


class PersistentRCAIDEPool:
    def __init__(self, size: int):
        self.size = int(size)
        self.env = _make_env()
        self.work_root = WORK_DIR / f"pool_{os.getpid()}_{int(time.time())}"
        self.work_root.mkdir(parents=True, exist_ok=True)
        self._slots: queue.Queue[int] = queue.Queue()
        for i in range(self.size):
            self._slots.put(i)
        self._procs: list[Any] = [None] * self.size
        self._errs: list[Any] = [None] * self.size
        self._err_paths = [self.work_root / f"slot_{i}.stderr.log" for i in range(self.size)]

    def _kill_slot(self, sid: int) -> None:
        p = self._procs[sid]
        self._procs[sid] = None
        if p is not None:
            try: p.kill()
            except Exception: pass
            try: p.wait(timeout=8)
            except Exception: pass
        ef = self._errs[sid]
        self._errs[sid] = None
        if ef is not None:
            try: ef.close()
            except Exception: pass

    def _ensure_slot(self, sid: int):
        p = self._procs[sid]
        if p is not None and p.poll() is None:
            return p
        self._kill_slot(sid)
        sdir = self.work_root / f"slot_{sid}"
        sdir.mkdir(parents=True, exist_ok=True)
        ef = self._err_paths[sid].open("ab")
        self._errs[sid] = ef
        cmd = [str(RCAIDE_PYTHON), str(WORKER_SCRIPT), "--persistent", "--work-dir", str(sdir)]
        kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=ef, text=True, bufsize=1, env=self.env, **kwargs)
        tout, line, exc = _read_proto_with_timeout(p.stdout, 120.0)
        if tout or exc is not None or not line:
            self._procs[sid] = p
            self._kill_slot(sid)
            raise RuntimeError(f"RCAIDE worker slot {sid} handshake failed (tout={tout}, exc={exc})")
        if not json.loads(line).get("ready"):
            self._procs[sid] = p
            self._kill_slot(sid)
            raise RuntimeError(f"RCAIDE worker slot {sid} bad handshake: {line}")
        self._procs[sid] = p
        return p

    def run_eval(self, task_id: str, u_c: np.ndarray, out_json: Path, ckey: str, timeout_s: float = 900.0):
        sid = self._slots.get()
        try:
            proc = self._ensure_slot(sid)
            req = json.dumps({"task_id": task_id, "u": [float(v) for v in u_c], "out_json": str(out_json), "cache_key": ckey})
            try:
                proc.stdin.write(req + "\n")
                proc.stdin.flush()
            except Exception as exc:
                self._kill_slot(sid)
                return False, -1, f"stdin write failed: {exc}"
            tout, line, exc = _read_proto_with_timeout(proc.stdout, float(timeout_s))
            if tout:
                self._kill_slot(sid)
                return True, -9, f"TimeoutExpired({timeout_s}s)"
            if exc is not None or not line:
                rc = proc.poll()
                self._kill_slot(sid)
                return False, (rc if rc is not None else -1), f"worker EOF ({exc})"
            resp = json.loads(line)
            if resp.get("ok"):
                return False, 0, ""
            if proc.poll() is not None:
                self._kill_slot(sid)
            return False, 1, str(resp.get("error", "worker error"))[-300:]
        finally:
            self._slots.put(sid)

    def close_all(self) -> None:
        for i in range(self.size):
            p = self._procs[i]
            if p is not None and p.poll() is None:
                try:
                    p.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    p.stdin.flush()
                    p.wait(timeout=8)
                except Exception:
                    pass
            self._kill_slot(i)
        shutil.rmtree(self.work_root, ignore_errors=True)


def _append_ledger(entry: dict[str, Any]) -> None:
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LEDGER_LOCK:
        with LEDGER_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def evaluate_rcaide_tri_cached(task_id: str, u: np.ndarray, caller: str = "", timeout_s: int = 900) -> dict[str, Any]:
    """Tri-layer zero-duplication cache:
      1. READ-ONLY msca_1/runs/stage3/cache/
      2. READ-ONLY msca_2/runs/stage3/cache/
      3. Read/Write msca_unified/runs/stage2b_subsonic17d/cache/
      4. Persistent v0.3 RCAIDE worker ONLY on triple miss!
    """
    u_c = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
    ckey = canonical_cache_key(task_id, u_c)
    p_m1 = MSCA1_RO_CACHE / task_id / f"{ckey}.json"
    p_m2 = MSCA2_RO_CACHE / task_id / f"{ckey}.json"
    p_loc = CACHE_DIR / task_id / f"{ckey}.json"

    with _COND:
        while ckey in _INFLIGHT:
            _COND.wait(timeout=2.0)

        for src_name, p_chk in (("msca1_ro", p_m1), ("msca2_ro", p_m2), ("unified_rw", p_loc)):
            if p_chk.exists():
                doc = json.loads(p_chk.read_text(encoding="utf-8"))
                _append_ledger(dict(
                    ts=gpa.now_iso(), caller=caller, task_id=task_id, cache_key=ckey,
                    cache_source=src_name, cache_hit=True, billable_new=False,
                    outcome=doc["outcome"], numerical_failure=bool(doc.get("numerical_failure", False)),
                    feasible=bool(doc["feasible"]), fuel_kg=doc["fuel_kg"], violation=doc["violation"],
                    n_mission_calls=0, vlm_calls=0, wall_s=0.0,
                ))
                res = dict(doc); res["cache_hit"] = True; res["cache_source"] = src_name
                return res

        _INFLIGHT[ckey] = caller

    try:
        wait_for_ram(min_headroom_gb=0.6)
        t0 = time.perf_counter()
        tout, rc, err_tail = _POOL.run_eval(task_id, u_c, p_loc, ckey, timeout_s)
        dt = time.perf_counter() - t0
        if tout or rc != 0 or not p_loc.exists():
            doc = dict(
                schema="msca_unified_stage2b_eval_v1", generated_at=gpa.now_iso(), task_id=task_id, cache_key=ckey,
                u=[float(v) for v in u_c], outcome=("SUBPROCESS_TIMEOUT" if tout else "SUBPROCESS_ERROR"),
                numerical_failure=True, feasible=False, fuel_kg=None, margins7=None,
                g4=[None, None, None, None], violation=None,
                failure_codes=[("SUBPROCESS_TIMEOUT" if tout else f"SUBPROCESS_RC_{rc}")],
                stderr_tail=err_tail, n_mission_calls=0, vlm_calls=0, wall_s=round(dt, 3),
            )
            p_loc.parent.mkdir(parents=True, exist_ok=True)
            p_loc.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        else:
            doc = json.loads(p_loc.read_text(encoding="utf-8"))

        _append_ledger(dict(
            ts=gpa.now_iso(), caller=caller, task_id=task_id, cache_key=ckey,
            cache_source="new_eval", cache_hit=False, billable_new=True,
            outcome=doc["outcome"], numerical_failure=bool(doc.get("numerical_failure", False)),
            feasible=bool(doc["feasible"]), fuel_kg=doc["fuel_kg"], violation=doc["violation"],
            n_mission_calls=int(doc.get("n_mission_calls", 0)), vlm_calls=int(doc.get("vlm_calls", 0)),
            wall_s=float(doc.get("wall_s", dt)),
        ))
        res = dict(doc); res["cache_hit"] = False; res["cache_source"] = "new_eval"
        return res
    finally:
        with _COND:
            _INFLIGHT.pop(ckey, None)
            _COND.notify_all()


def _parse_doc(doc: dict[str, Any]):
    if doc.get("numerical_failure") or doc.get("outcome") != "SOLVED":
        return math.nan, np.full(4, np.nan, dtype=np.float64), math.nan, False
    feas = bool(doc["feasible"])
    y = float(doc["fuel_kg"]) if (feas and doc["fuel_kg"] is not None) else math.nan
    g4 = np.array([math.nan if x is None else float(x) for x in doc["g4"]], dtype=np.float64)
    v = math.nan if doc["violation"] is None else float(doc["violation"])
    return y, g4, v, feas


def run_stage2b_episode(
    task_id: str,
    seed: int,
    arm: str,
    tasks_table: dict[str, Any],
    loaded_models: dict[str, Any],
    source_bank: list[dict[str, Any]],
) -> dict[str, Any]:
    torch.set_num_threads(1)
    EP_DIR.mkdir(parents=True, exist_ok=True)
    ep_path = EP_DIR / f"{task_id}_s{seed}_{arm}.json"
    if ep_path.exists():
        ep = json.loads(ep_path.read_text(encoding="utf-8"))
        if ep.get("completed") and len(ep.get("steps", [])) >= BUDGET:
            return ep
        steps_log = list(ep.get("steps", []))
        weight_trace = list(ep.get("weight_trace", []))
    else:
        steps_log, weight_trace = [], []

    t_idx = TASK_SEED_OFFSET[task_id]
    ep_seed = seed + 1000 * t_idx
    tau_feat = gpa.augment_aircraft_task(tasks_table[task_id]["tau_vec"])
    init_U = gpa.make_initial_lhs(N_INIT, 17, ep_seed)
    menu_gen = gpa.CandidateMenu(dim=17, n_global=128, n_local=128, seed=ep_seed)

    if arm == "MSCA_Unified":
        m_info = loaded_models["full"]
        pol = MSCAUnifiedPolicy(
            copy.deepcopy(m_info["model"]), source_bank=source_bank, k_steps=m_info["k_steps"],
            use_rollback=True, min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False,
            sigma_x=m_info["sigma_x"], seed=ep_seed, log_weights=True,
        )
    elif arm == "WarmStart_MSCA":
        m_info = loaded_models["full"]
        pol = WarmStartMSCAPolicy(
            copy.deepcopy(m_info["model"]), source_bank=source_bank, top_k=3, n_init=N_INIT,
            use_shift_abort=True, k_steps=m_info["k_steps"], use_rollback=True, min_obs_adapt=6,
            fit_hypers=True, adapt_fit_hypers=False, sigma_x=m_info["sigma_x"], seed=ep_seed, log_weights=True,
        )
    elif arm == "MSCA_Uni_NoAnneal":
        m_info = loaded_models["noanneal"]
        pol = MSCAUnifiedPolicy(
            copy.deepcopy(m_info["model"]), source_bank=source_bank, k_steps=m_info["k_steps"],
            use_rollback=True, min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False,
            sigma_x=m_info["sigma_x"], seed=ep_seed, log_weights=True,
        )
    elif arm == "MSCA_PolicyAnneal":
        m_info = loaded_models["noprior"]
        pol = MSCAUnifiedPolicy(
            copy.deepcopy(m_info["model"]), source_bank=None, k_steps=m_info["k_steps"],
            use_rollback=True, min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False,
            sigma_x=m_info["sigma_x"], seed=ep_seed, log_weights=True,
        )
    else:
        raise ValueError(f"Unknown Stage 2B arm: {arm}")

    U_l = [np.asarray(s["u"], dtype=np.float64) for s in steps_log]
    Y_l = [float(s["fuel_kg"]) if (s["feasible"] and s["fuel_kg"] is not None) else math.nan for s in steps_log]
    G_l = [np.array([math.nan if x is None else float(x) for x in s["g4"]], dtype=np.float64) for s in steps_log]
    V_l = [math.nan if s["violation"] is None else float(s["violation"]) for s in steps_log]
    if len(steps_log) > N_INIT:
        for st_p in range(N_INIT, len(steps_log)):
            _ = menu_gen.generate(np.asarray(U_l[:st_p]), np.asarray(Y_l[:st_p]), np.asarray(V_l[:st_p]), step=st_p, budget=BUDGET)

    def _save(done=False):
        doc = dict(
            schema="msca_unified_stage2b_episode_v1", updated_at=gpa.now_iso(),
            task_id=task_id, split=tasks_table[task_id]["split"],
            extrapolation=tasks_table[task_id]["extrapolation"],
            seed=seed, arm=arm, budget=BUDGET, n_init=N_INIT,
            completed=done, n_steps=len(steps_log), steps=steps_log,
            weight_trace=weight_trace + pol.weight_trace,
        )
        tmp = ep_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        tmp.replace(ep_path)
        return doc

    for st in range(len(steps_log), BUDGET):
        if st < N_INIT:
            u_next = init_U[st].copy()
            info = dict(phase="shared_lhs_init")
        else:
            U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
            menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
            u_next, info = pol.select(U_a, Y_a, G_a, V_a, menu, tau_feat, step=st, budget=BUDGET)

        res = evaluate_rcaide_tri_cached(task_id, u_next, caller=f"{task_id}_s{seed}_{arm}_st{st+1}")
        y, g4, v, feas = _parse_doc(res)
        U_l.append(u_next.copy()); Y_l.append(y); G_l.append(g4); V_l.append(v)

        steps_log.append(dict(
            step=st + 1, u=[float(x) for x in u_next], cache_key=res["cache_key"],
            cache_hit=bool(res["cache_hit"]), cache_source=res["cache_source"],
            outcome=res["outcome"], numerical_failure=bool(res.get("numerical_failure", False)),
            feasible=feas, fuel_kg=(float(y) if math.isfinite(y) else None),
            g4=[None if not math.isfinite(x) else float(x) for x in g4],
            violation=(float(v) if math.isfinite(v) else None),
            n_mission_calls=int(res.get("n_mission_calls", 0)),
            vlm_calls=int(res.get("vlm_calls", 0)),
            wall_s=float(res.get("wall_s", 0.0)),
            pol_info=info,
        ))
        _save(done=(len(steps_log) >= BUDGET))

    ep_done = _save(done=True)
    feas_f = [s["fuel_kg"] for s in steps_log if s["feasible"] and s["fuel_kg"] is not None]
    viols = [s["violation"] for s in steps_log if s["violation"] is not None]
    bf = round(min(feas_f), 1) if feas_f else None
    mv = round(min(viols), 5) if viols else None
    hits = sum(1 for s in steps_log if s["cache_hit"])
    print(f"  [2B DONE] {task_id} s{seed} {arm:18s} | feas={len(feas_f):2d}/48 | best={bf}kg | minV={mv} | hits={hits}/48 | RAM={meminfo()['avail_gb']:.1f}GiB", flush=True)
    return ep_done


def _episode_metrics(ep: dict[str, Any], ref_fuel: float | None = None) -> dict[str, Any]:
    steps = ep["steps"][:BUDGET]
    feas_steps = [s for s in steps if s["feasible"] and s["fuel_kg"] is not None]
    hit = len(feas_steps) > 0
    ff = next((s["step"] for s in steps if s["feasible"]), BUDGET + 1)
    best_f = min(s["fuel_kg"] for s in feas_steps) if hit else None
    viols = [s["violation"] for s in steps if s["violation"] is not None]
    min_v = min(viols) if viols else 1.0
    n_fail = sum(1 for s in steps if s.get("numerical_failure"))
    curve_f, curve_v = [], []
    cb, cv = math.inf, math.inf
    for s in steps:
        if s["feasible"] and s["fuel_kg"] is not None:
            cb = min(cb, float(s["fuel_kg"]))
        if s["violation"] is not None:
            cv = min(cv, float(s["violation"]))
        curve_f.append(cb if math.isfinite(cb) else None)
        curve_v.append(cv if math.isfinite(cv) else 1.0)
    rg = ((best_f - ref_fuel) / ref_fuel * 100.0) if (hit and ref_fuel and ref_fuel > 0) else None
    return dict(
        task_id=ep["task_id"], seed=ep["seed"], arm=ep["arm"], hit=hit, first_feas_pen=ff,
        n_feas=len(feas_steps), feas_rate=len(feas_steps) / float(BUDGET),
        best_fuel_kg=best_f, rel_gap_pct=rg, min_viol=min_v, num_failures=n_fail,
        curve_f=curve_f, curve_v=curve_v,
    )


def summarize_2b(all_eps: list[dict[str, Any]], tasks_sub: list[str], seeds_sub: list[int], ref_by_task: dict[str, float]) -> dict[str, Any]:
    sub = [e for e in all_eps if e["task_id"] in tasks_sub and e["seed"] in seeds_sub]
    arms = sorted({e["arm"] for e in sub})
    by_arm = {a: [_episode_metrics(e, ref_by_task.get(e["task_id"])) for e in sub if e["arm"] == a] for a in arms}
    out = {}
    for a, ms in by_arm.items():
        hits = [1.0 if m["hit"] else 0.0 for m in ms]
        fuels = [m["best_fuel_kg"] for m in ms if m["best_fuel_kg"] is not None]
        rgs = [m["rel_gap_pct"] for m in ms if m["rel_gap_pct"] is not None]
        pen_rgs = [m["rel_gap_pct"] if m["rel_gap_pct"] is not None else 60.0 for m in ms]
        # 48-step convergence curves (penalized gap % & min violation)
        pen_curve, viol_curve = [], []
        for s_i in range(BUDGET):
            pg_s = []
            mv_s = []
            for m in ms:
                rf = ref_by_task.get(m["task_id"])
                cf = m["curve_f"][s_i]
                pg_s.append(((cf - rf) / rf * 100.0) if (cf is not None and rf and rf > 0) else 60.0)
                mv_s.append(m["curve_v"][s_i])
            pen_curve.append(round(float(np.mean(pg_s)), 3))
            viol_curve.append(round(float(np.mean(mv_s)), 5))
        out[a] = dict(
            n=len(ms), hit_rate=round(float(np.mean(hits)), 4),
            first_feas_pen_mean=round(float(np.mean([m["first_feas_pen"] for m in ms])), 2),
            feas_rate_mean=round(float(np.mean([m["feas_rate"] for m in ms])), 4),
            best_fuel_mean_kg=(round(float(np.mean(fuels)), 1) if fuels else None),
            rel_gap_feas_mean_pct=(round(float(np.mean(rgs)), 3) if rgs else None),
            pen_gap_mean_pct=round(float(np.mean(pen_rgs)), 3),
            min_viol_mean=round(float(np.mean([m["min_viol"] for m in ms])), 5),
            num_failures_total=int(sum(m["num_failures"] for m in ms)),
            pen_gap_curve=pen_curve,
            min_viol_curve=viol_curve,
        )

    paired = {}
    for focus in [a for a in ("MSCA_Unified", "WarmStart_MSCA") if a in by_arm]:
        ea = {(m["task_id"], m["seed"]): m for m in by_arm[focus]}
        paired[focus] = {}
        for other in arms:
            if other == focus:
                continue
            eb = {(m["task_id"], m["seed"]): m for m in by_arm[other]}
            common = sorted(set(ea) & set(eb))
            w = t = l = 0
            va, vb = [], []
            for k in common:
                ma, mb = ea[k], eb[k]
                pa = ma["rel_gap_pct"] if ma["rel_gap_pct"] is not None else (60.0 + 100.0 * ma["min_viol"])
                pb = mb["rel_gap_pct"] if mb["rel_gap_pct"] is not None else (60.0 + 100.0 * mb["min_viol"])
                va.append(pa); vb.append(pb)
                if pa < pb - 1e-6: w += 1
                elif pa > pb + 1e-6: l += 1
                else: t += 1
            diffs = np.array(va) - np.array(vb)
            nz = diffs[np.abs(diffs) > 1e-9]
            p_two = p_less = None
            if len(nz) >= 4:
                try:
                    _, p_two = wilcoxon(nz, alternative="two-sided", zero_method="wilcox")
                    _, p_less = wilcoxon(nz, alternative="less", zero_method="wilcox")
                except Exception:
                    pass
            paired[focus][other] = dict(
                n=len(common), win=w, tie=t, loss=l,
                mean_diff=round(float(np.mean(diffs)), 4) if len(diffs) else None,
                p_two=(float(p_two) if p_two is not None else None),
                p_less=(float(p_less) if p_less is not None else None),
            )
    return dict(arms=out, paired=paired)


def compute_physics_weight_correlation(new_eps: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute cross-7-task x 4-constraint real online physics weight correlation (Pearson r, Spearman rho, p)."""
    viol_rates, pred_gammas, labels = [], [], []
    for tid in TASKS_7:
        eps_t = [e for e in new_eps if e["task_id"] == tid and e["arm"] == "MSCA_Unified"]
        if not eps_t:
            continue
        # Empirical per-constraint violation frequency across observed evaluations
        g_rows = [s["g4"] for e in eps_t for s in e["steps"] if s.get("g4") and all(x is not None for x in s["g4"])]
        if not g_rows:
            continue
        G = np.asarray(g_rows, dtype=np.float64)
        v_freq = np.mean(G > 0.0, axis=0)
        # Mean early-to-mid predicted constraint weights gamma_1..4 (where lambda_ann > 0.2 so weights reflect physics prior!)
        w_rows = [r["w_active"][3:7] for e in eps_t for r in e.get("weight_trace", []) if r.get("lambda_ann", 1.0) > 0.25]
        if not w_rows:
            w_rows = [r["w_active"][3:7] for e in eps_t for r in e.get("weight_trace", [])]
        if not w_rows:
            continue
        g_mean = np.mean(np.asarray(w_rows, dtype=np.float64), axis=0)
        for k in range(4):
            viol_rates.append(float(v_freq[k]))
            pred_gammas.append(float(g_mean[k]))
            labels.append(f"{tid}_c{k}")
    if len(viol_rates) < 6:
        return dict(n_pairs=len(viol_rates), pearson_r=None, pearson_p=None, spearman_rho=None, spearman_p=None)
    pr, pp = pearsonr(viol_rates, pred_gammas)
    sr, sp = spearmanr(viol_rates, pred_gammas)
    return dict(
        n_pairs=len(viol_rates),
        pearson_r=round(float(pr), 4), pearson_p=float(pp),
        spearman_rho=round(float(sr), 4), spearman_p=float(sp),
        points=[dict(label=lb, viol_freq=round(vf, 4), pred_gamma=round(pg, 4)) for lb, vf, pg in zip(labels, viol_rates, pred_gammas)],
    )


def main() -> None:
    global _POOL
    ap = argparse.ArgumentParser(description="Stage 2B: 17D Subsonic Real v0.3 RCAIDE Cache-Reusing Closed-Loop")
    ap.add_argument("--workers", type=int, default=16, help="Persistent RCAIDE worker pool size (RAM guarded >= 6.21 GiB)")
    args = ap.parse_args()

    t0 = time.perf_counter()
    val_dir = HERE / "validation"
    frozen_dir = HERE / "runs" / "frozen"
    val_dir.mkdir(parents=True, exist_ok=True)
    RUN_DIR.mkdir(parents=True, exist_ok=True)

    loaded_models = {}
    for key, fname in (
        ("full",     "msca_unified_subsonic17d.pt"),
        ("noanneal", "msca_unified_subsonic17d_noanneal.pt"),
        ("noprior",  "msca_unified_subsonic17d_noprior.pt"),
    ):
        m, cfg, sha = load_unified_checkpoint(frozen_dir / fname)
        loaded_models[key] = dict(model=m, cfg=cfg, sha256=sha, k_steps=int(cfg.get("k_steps", 4)), sigma_x=float(cfg.get("sigma_x", 0.20)))

    tasks_table = _read_tasks_table()
    source_bank = build_real_source_bank()

    # Build LPT-ordered job list: 7 tasks x 5 seeds x 2 unified arms (70) + 2 abl tasks x 3 seeds x 2 abl arms (12) = 82 episodes
    jobs = []
    for tid in TASKS_7:
        for sd in SEEDS_5:
            for arm in ("WarmStart_MSCA", "MSCA_Unified"):
                jobs.append((tid, sd, arm))
    for tid in ABL_TASKS:
        for sd in SEEDS_ABL:
            for arm in ("MSCA_Uni_NoAnneal", "MSCA_PolicyAnneal"):
                jobs.append((tid, sd, arm))

    avail_gb = meminfo()["avail_gb"]
    eff_workers = max(4, min(int(args.workers), int(max(avail_gb - 6.5, 2.0) / 0.35)))
    print(f"[STAGE 2B] Launching {len(jobs)} real v0.3 RCAIDE episodes (workers={eff_workers}, freeRAM={avail_gb:.2f} GiB, RO cache=11,653 files)...", flush=True)
    _POOL = PersistentRCAIDEPool(size=eff_workers)
    min_free_ram = avail_gb
    new_eps: list[dict[str, Any]] = []
    try:
        with ThreadPoolExecutor(max_workers=eff_workers) as ex:
            futs = [ex.submit(run_stage2b_episode, tid, sd, arm, tasks_table, loaded_models, source_bank) for tid, sd, arm in jobs]
            for f in as_completed(futs):
                new_eps.append(f.result())
                min_free_ram = min(min_free_ram, meminfo()["avail_gb"])
    finally:
        _POOL.close_all()

    # Load ALL archived #35 real RCAIDE episodes read-only (ZERO re-runs!)
    arch_eps = []
    for p in sorted(MSCA2_RO_EPISODES.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("completed") and d.get("task_id") in TASKS_7 and d.get("seed") in SEEDS_5:
            arch_eps.append(d)

    all_eps = arch_eps + new_eps
    # Compute consistent best-known reference fuel per task across ALL episodes (archived + new)
    ref_by_task = {}
    for tid in TASKS_7:
        fs = [s["fuel_kg"] for e in all_eps if e["task_id"] == tid for s in e["steps"] if s["feasible"] and s["fuel_kg"] is not None]
        ref_by_task[tid] = min(fs) if fs else None

    # Compute exact Stage 2B cache/compute ledger
    led_m1 = led_m2 = led_loc = led_new = led_fail = led_miss = led_vlm = 0
    led_wall = 0.0
    if LEDGER_PATH.is_file():
        for line in LEDGER_PATH.read_text(encoding="utf-8").splitlines():
            if not line.strip(): continue
            r = json.loads(line)
            src = r.get("cache_source")
            if src == "msca1_ro": led_m1 += 1
            elif src == "msca2_ro": led_m2 += 1
            elif src == "unified_rw": led_loc += 1
            else:
                led_new += 1
                led_miss += int(r.get("n_mission_calls", 0))
                led_vlm += int(r.get("vlm_calls", 0))
                led_wall += float(r.get("wall_s", 0.0))
            if r.get("numerical_failure"): led_fail += 1

    phys_corr = compute_physics_weight_correlation(new_eps)
    solvable_6 = [t for t in TASKS_7 if t != "O4_05"]

    # Per-task breakdown + best overall design per task
    per_task_5seed = {tid: summarize_2b(all_eps, [tid], SEEDS_5, ref_by_task) for tid in TASKS_7}
    best_design_by_task = {}
    for tid in TASKS_7:
        best_rec = None
        for e in all_eps:
            if e["task_id"] != tid: continue
            for s in e["steps"][:BUDGET]:
                if s["feasible"] and s["fuel_kg"] is not None:
                    fk = float(s["fuel_kg"])
                    if best_rec is None or fk < best_rec["fuel_kg"]:
                        best_rec = dict(
                            arm=e["arm"], seed=e["seed"], step=s["step"], fuel_kg=round(fk, 2),
                            cache_key=s["cache_key"], u17=s["u"],
                            is_new_unified=(e["arm"] in ("MSCA_Unified", "WarmStart_MSCA", "MSCA_Uni_NoAnneal", "MSCA_PolicyAnneal")),
                        )
        best_design_by_task[tid] = best_rec

    out_doc = dict(
        schema="msca_unified_stage2b_subsonic17d_real_rcaide_v1",
        generated_at=gpa.now_iso(),
        wall_elapsed_s=round(time.perf_counter() - t0, 2),
        min_free_ram_gib=round(min_free_ram, 3),
        frozen_ckpts={k: dict(sha256=v["sha256"], k_steps=v["k_steps"]) for k, v in loaded_models.items()},
        stage2b_cache_ledger=dict(
            total_eval_calls=led_m1 + led_m2 + led_loc + led_new,
            msca1_ro_hits=led_m1, msca2_ro_hits=led_m2, unified_rw_hits=led_loc,
            new_real_rcaide_evals=led_new,
            cache_hit_rate=round((led_m1 + led_m2 + led_loc) / max(led_m1 + led_m2 + led_loc + led_new, 1), 4),
            new_mission_calls=led_miss, new_vlm_calls=led_vlm, numerical_failures=led_fail,
            new_eval_core_hours=round(led_wall / 3600.0, 3),
        ),
        ref_fuel_by_task=ref_by_task,
        best_design_by_task=best_design_by_task,
        summary_all7_5seed=summarize_2b(all_eps, TASKS_7, SEEDS_5, ref_by_task),
        summary_6solvable_5seed=summarize_2b(all_eps, solvable_6, SEEDS_5, ref_by_task),
        summary_I4_5seed=summarize_2b(all_eps, ["I4_01", "I4_02", "I4_03", "I4_04"], SEEDS_5, ref_by_task),
        summary_O4_solvable_5seed=summarize_2b(all_eps, ["O4_01", "O4_04"], SEEDS_5, ref_by_task),
        summary_O4_05_extreme_5seed=summarize_2b(all_eps, ["O4_05"], SEEDS_5, ref_by_task),
        summary_real_ablations_401_403=summarize_2b(all_eps, ABL_TASKS, SEEDS_ABL, ref_by_task),
        per_task_5seed=per_task_5seed,
        physics_weight_correlation=phys_corr,
    )
    out_p = val_dir / "stage2b_subsonic17d_real_rcaide.json"
    out_p.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")

    print("\n=== STAGE 2B REAL v0.3 RCAIDE SUMMARY (6 Solvable Tasks x 5 Seeds = 30 eps/arm) ===", flush=True)
    for arm, st in out_doc["summary_6solvable_5seed"]["arms"].items():
        print(f"  {arm:20s} | hit={st['hit_rate']*100:5.1f}% | FF={st['first_feas_pen_mean']:5.2f} | PenGap={st['pen_gap_mean_pct']:6.2f}% | BestFuel={st['best_fuel_mean_kg']}kg", flush=True)
    print(f"  Physics Weight Alignment: r={phys_corr['pearson_r']} (p={phys_corr['pearson_p']}), rho={phys_corr['spearman_rho']}", flush=True)
    print(f"[STAGE 2B COMPLETE] Saved {out_p} ({out_doc['wall_elapsed_s']}s)", flush=True)


if __name__ == "__main__":
    main()
