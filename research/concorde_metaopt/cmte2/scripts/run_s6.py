"""Run the CMTE#2 S6 route-B main matrix on the twelve sealed test tasks."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time


def _normalise_temp() -> None:
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
    scratch = os.path.join(repo_root, "_pytmp")
    os.makedirs(scratch, exist_ok=True)
    for name in ("TEMP", "TMP", "TMPDIR"):
        value = os.environ.get(name)
        if value:
            match = re.match(r"^/([a-zA-Z])/(.*)$", value)
            if match:
                value = "%s:/%s" % (match.group(1).upper(), match.group(2))
        os.environ[name] = value or scratch
    os.environ["TEMP"] = os.environ["TMP"] = os.environ["TMPDIR"] = scratch


_normalise_temp()

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import evaluator as evaluator_mod  # noqa: E402
from research.concorde_metaopt.cmte1 import m1 as m1_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import contract, models, route_b, s3b, s6, split as split_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import ledger as ledger_mod  # noqa: E402

RESULTS = os.path.join(REPO_ROOT, "results", "cmte2")
LEDGER_DIR = os.path.join(RESULTS, "ledger")
P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")
DESIGN_CONFIG = os.path.join(
    REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml"
)


def _load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _save_json(path: str, payload) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        handle.write("\n")


def _trained_to_json(trained: dict) -> dict:
    """Strip the in-memory numpy policy and keep the JSON-safe description."""
    payload = {}
    for key, block in trained.items():
        payload[key] = {name: value for name, value in block.items() if name != "policy"}
    return payload


def _load_bundles(root: str, seeds) -> dict:
    return {int(seed): models.load_bundle(models.bundle_directory(root, int(seed))) for seed in seeds}


def _train_or_load_policies(banks, cache_path: str, *, force: bool, progress) -> dict:
    if not force and os.path.exists(cache_path):
        payload = _load_json(cache_path)
        print(
            "[s6] reused trained policy bodies from %s (fingerprints %s)"
            % (cache_path, {key: block.get("fingerprint") for key, block in payload.items() if isinstance(block, dict)}),
            flush=True,
        )
        return payload
    start = time.time()
    trained = route_b.train_group_policies(
        banks,
        seed=int(s3b.POLICY_SEED),
        meta_steps=int(s3b.META_STEPS),
        supervised_steps=int(s3b.SUPERVISED_STEPS),
        tasks_per_batch=int(s3b.TASKS_PER_BATCH),
        progress=progress,
    )
    payload = _trained_to_json(trained)
    payload["_training_seconds"] = time.time() - start
    payload["_n_source_banks"] = len(banks)
    _save_json(cache_path, payload)
    print("[s6] trained both policy bodies in %.1f s -> %s" % (time.time() - start, cache_path), flush=True)
    return payload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the CMTE#2 S6 route-B main matrix")
    parser.add_argument("--seeds", nargs="*", type=int, default=list(s6.REPEAT_SEEDS))
    parser.add_argument("--budget", type=int, default=s6.BUDGET)
    parser.add_argument("--output", default=os.path.join(RESULTS, "s6"))
    parser.add_argument("--bundles", default=os.path.join(RESULTS, "models"))
    parser.add_argument("--p1", default=P1_ROOT)
    parser.add_argument("--lattice", nargs=2, type=int, default=(20, 10))
    parser.add_argument("--groups", nargs="*", default=list(s6.GROUPS))
    parser.add_argument("--tasks", nargs="*", default=list(s6.TASK_IDS))
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--retrain-policies", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args(argv)

    split = split_mod.build_split()
    report = split_mod.validate_split(split)
    print(
        "[s6] split %s, %d source / %d val / %d test tasks"
        % (
            split_mod.split_fingerprint(split)[:16],
            report["n_source"],
            report["n_val"],
            report["n_test"],
        ),
        flush=True,
    )
    bundles = _load_bundles(args.bundles, args.seeds)
    print("[s6] loaded %d frozen bundles: %s" % (len(bundles), sorted(bundles)), flush=True)

    corpus = m1_mod.load_corpus(split, args.p1, splits=("source",))
    source_ids = [task.task_id for task in split["source"]]
    print("[s6] loaded %d source tasks with P1 labels" % (len(corpus.tasks),), flush=True)
    banks = s3b.build_source_banks(corpus, source_ids)
    source_scale = s3b.source_scale_reference(banks)
    print(
        "[s6] %d source banks, %d labels each, frozen reward scale %.6f"
        % (len(banks), len(banks[0].pool), source_scale),
        flush=True,
    )

    policies_path = os.path.join(args.output, "trained_policies.json")
    trained = _train_or_load_policies(
        banks,
        policies_path,
        force=bool(args.retrain_policies),
        progress=lambda message: print("[s6] " + str(message), flush=True),
    )

    # The counterfactual probe is a no-cost diagnostic: it never buys a label.  It is
    # run on the first frozen S6 test task so S6 does not touch a validation task.
    probe_tasks = s6.frozen_tasks(split)
    probe_task = probe_tasks[0]
    probe = {}
    for group in args.groups:
        if group == "B0_GP_EI_REFERENCE":
            continue
        policy = route_b.group_policy(trained, group)
        probe[group] = s3b.counterfactual_probe(
            policy,
            probe_task,
            list(probe_tasks[1:2]),
            route_b.candidate_pool(
                probe_task, s6.BANK_SEED, size=int(contract.ROUTE_B_CANDIDATE_POOL)
            )[:32],
            source_scale=source_scale,
        )
    _save_json(os.path.join(args.output, "policy_counterfactuals.json"), probe)
    print("[s6] counterfactual probe on %s: %s" % (probe_task.task_id, json.dumps(probe, sort_keys=True)), flush=True)

    ledger = ledger_mod.CMTE2Ledger(
        LEDGER_DIR, stage_caps=contract.STAGE_BUDGETS, total_cap=contract.TOTAL_BUDGET
    )
    evaluator = evaluator_mod.FixedAlphaEvaluator(
        REPO_ROOT, DESIGN_CONFIG, lattice=(int(args.lattice[0]), int(args.lattice[1]))
    )
    start = time.time()
    summary = s6.run_s6(
        split,
        ledger,
        args.output,
        evaluator,
        bundles,
        trained,
        seeds=tuple(int(seed) for seed in args.seeds),
        groups=tuple(args.groups),
        budget=int(args.budget),
        source_scale=float(source_scale),
        require_full_cap=not args.allow_partial,
        progress=s6.make_progress(),
        resume=not args.no_resume,
    )
    summary["elapsed_seconds"] = time.time() - start
    summary["lattice"] = [int(args.lattice[0]), int(args.lattice[1])]
    summary["evaluator_provenance"] = evaluator.provenance()
    summary["ledger"] = ledger.summary()
    summary["ledger_consistency"] = ledger.assert_consistent()
    summary["budget_report"] = contract.validate_budget_report()
    summary["counterfactuals"] = probe
    summary["policy_training_seconds"] = trained.get("_training_seconds")
    summary["s1_selection"] = {
        "policy_seed": int(s3b.POLICY_SEED),
        "meta_steps": int(s3b.META_STEPS),
        "supervised_steps": int(s3b.SUPERVISED_STEPS),
        "meta_fingerprint": trained["META_OBJECTIVE"]["fingerprint"],
        "supervised_fingerprint": trained["SUPERVISED_IMITATION"]["fingerprint"],
    }
    path = os.path.join(args.output, "s6_summary.json")
    _save_json(path, summary)
    print(
        "[s6] charged %d, %d rollouts, %.1f s -> %s"
        % (summary["charged"], summary["n_rollouts"], summary["elapsed_seconds"], path),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())