import argparse
import json
import os
import sys
import time

from pathlib import Path


def _normalise_temp():
    for name in ("TEMP", "TMP", "TMPDIR"):
        value = os.environ.get(name)
        if value and value.startswith("/"):
            drive = value[1]
            rest = value[2:].replace("/", "/")
            os.environ[name] = "%s:/%s" % (drive.upper(), rest.lstrip("/"))


HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]


def main(argv):
    _normalise_temp()
    scratch = REPO_ROOT / "_pytmp"
    scratch.mkdir(parents=True, exist_ok=True)
    os.environ["TEMP"] = str(scratch)
    os.environ["TMP"] = str(scratch)
    sys.path.insert(0, str(REPO_ROOT))

    import numpy as np

    from research.concorde_metaopt.cmte1 import m1 as m1_mod
    from research.concorde_metaopt.cmte2 import contract, route_b, split as split_mod

    parser = argparse.ArgumentParser(description="Route-B meta outer-loop development probe")
    parser.add_argument("--output", default=str(REPO_ROOT / "results" / "cmte2" / "s1" / "route_b_probe.json"))
    parser.add_argument("--outer-steps", type=int, default=60)
    parser.add_argument("--tasks-per-batch", type=int, default=4)
    parser.add_argument("--train-tasks", type=int, default=8)
    parser.add_argument("--eval-tasks", type=int, default=4)
    parser.add_argument("--budget", type=int, default=int(contract.ROUTE_B_BUDGET))
    args = parser.parse_args(argv[1:])

    split = split_mod.build_split()
    corpus = m1_mod.load_corpus(split, str(REPO_ROOT / "results" / "cmte1" / "p1"), splits=("source",))
    total = int(args.train_tasks) + int(args.eval_tasks)
    ids = ["src_%02d" % index for index in range(1, total + 1)]
    banks = []
    for task_id in ids:
        task = corpus.tasks[task_id]
        features = np.asarray(corpus.task_features[task_id], dtype=float)
        labels = np.asarray(corpus.task_labels[task_id], dtype=float)
        table = {route_b.design_key(features[index]): float(labels[index]) for index in range(features.shape[0])}
        banks.append(route_b.build_task_bank(task, table, seed=contract.CMTE1_SPLIT_SEED))
    train_banks = banks[: int(args.train_tasks)]
    eval_banks = banks[int(args.train_tasks) :]

    theta0 = route_b.init_policy_parameters(seed=7)
    started = time.time()
    theta, records = route_b.meta_train_policy(
        train_banks,
        outer_steps=int(args.outer_steps),
        tasks_per_batch=int(args.tasks_per_batch),
        seed=7,
    )
    elapsed = time.time() - started

    def _scores(parameters, *, use_warmup):
        values = []
        for bank in eval_banks:
            if use_warmup:
                rollout = route_b.evaluate_policy(
                    parameters, bank, budget=int(args.budget), seed=7, adaptation_steps=0
                )
            else:
                rollout, _ = route_b.run_rollout(
                    parameters,
                    bank.task,
                    bank.suffix.serve,
                    bank.pool_suffix,
                    group="PROBE_NO_WARMUP",
                    budget=int(args.budget),
                    source_scale=bank.source_scale,
                    warmup=None,
                    behaviour="GREEDY_EVALUATION",
                    seed=7,
                )
                rollout.metadata["adaptation_steps"] = 0
                rollout.metadata["bank_side"] = "suffix"
            values.append(float(rollout.best_cl))
        return values

    untrained = _scores(theta0, use_warmup=True)
    trained = _scores(theta, use_warmup=True)
    untrained_only = _scores(theta0, use_warmup=False)
    trained_only = _scores(theta, use_warmup=False)
    returns = [float(record.outer_return) for record in records]
    window = max(1, len(returns) // 6)
    payload = {
        "schema": "cmte2.route_b_probe.v1",
        "campaign_id": contract.CAMPAIGN_ID,
        "base_sha": contract.BASE_SHA,
        "split_fingerprint": split_mod.split_fingerprint(split),
        "purpose": "development evidence that the route-B meta outer loop really updates its initialisation; not a confirmatory measurement",
        "aerodynamic_evaluations": 0,
        "pool_kind": "LABELLED_OFFLINE_POOL",
        "train_task_ids": [bank.task.task_id for bank in train_banks],
        "eval_task_ids": [bank.task.task_id for bank in eval_banks],
        "outer_steps": int(args.outer_steps),
        "tasks_per_batch": int(args.tasks_per_batch),
        "budget": int(args.budget),
        "elapsed_seconds": elapsed,
        "initial_parameter_fingerprint": route_b.policy_fingerprint(theta0),
        "final_parameter_fingerprint": route_b.policy_fingerprint(theta),
        "parameter_delta_norm": float(np.linalg.norm(theta - theta0)),
        "outer_return_first_window_mean": float(np.mean(returns[:window])),
        "outer_return_last_window_mean": float(np.mean(returns[-window:])),
        "gradient_norm_first": float(records[0].gradient_norm),
        "gradient_norm_last": float(records[-1].gradient_norm),
        "outer_return_curve": returns,
        "held_out_best_cl_untrained": untrained,
        "held_out_best_cl_trained": trained,
        "held_out_mean_untrained": float(np.mean(untrained)),
        "held_out_mean_trained": float(np.mean(trained)),
        "greedy_gain_on_held_out": float(np.mean(trained) - np.mean(untrained)),
        "policy_only_best_cl_untrained": untrained_only,
        "policy_only_best_cl_trained": trained_only,
        "policy_only_mean_untrained": float(np.mean(untrained_only)),
        "policy_only_mean_trained": float(np.mean(trained_only)),
        "policy_only_gain_on_held_out": float(np.mean(trained_only) - np.mean(untrained_only)),
        "records": [record.to_dict() for record in records],
        "caveat": (
            "the offline replay pool is the already-paid label set of each task, so the 16 warm-start points are drawn "
            "from the same suffix bank; the greedy policy therefore cannot be credited with the warm-start maximum. "
            "The official B matrix in S3B/S6 uses the 4096-candidate pool and the frozen expert model bonus."
        ),
    }
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")

    print("[route-b-probe] param delta %.6f" % payload["parameter_delta_norm"])
    print("[route-b-probe] outer return %.4f -> %.4f" % (payload["outer_return_first_window_mean"], payload["outer_return_last_window_mean"]))
    print("[route-b-probe] held out best_cl %.6f -> %.6f (gain %+.6f)" % (payload["held_out_mean_untrained"], payload["held_out_mean_trained"], payload["greedy_gain_on_held_out"]))
    print("[route-b-probe] policy-only best_cl %.6f -> %.6f (gain %+.6f)" % (payload["policy_only_mean_untrained"], payload["policy_only_mean_trained"], payload["policy_only_gain_on_held_out"]))
    print("[route-b-probe] wrote", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))