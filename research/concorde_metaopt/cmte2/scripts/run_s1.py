"""Entry point for stage S1 (zero aerodynamic cost)."""

from __future__ import annotations

import argparse
import os
import sys


def _normalise_temp() -> None:
    """Point TEMP/TMP at a native Windows path inside the worktree.

    MSYS-style paths such as ``/d/...`` make the OpenVSP C extension abort with
    0xC0000409, and the sandbox refuses to list directories created by
    ``tempfile.mkdtemp`` (mode 0o700), so everything writes under _pytmp.
    """
    repo_root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
    scratch = os.path.join(repo_root, "_pytmp")
    os.makedirs(scratch, exist_ok=True)
    os.environ["TEMP"] = scratch
    os.environ["TMP"] = scratch
    os.environ["TMPDIR"] = scratch


_normalise_temp()

REPO_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..")
)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte2 import contract, s1  # noqa: E402

P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")
DOCS_DIR = os.path.join(REPO_ROOT, "docs", "planning")


def _parse_argv(argv):
    parser = argparse.ArgumentParser(description="CMTE#2 S1 development stage (no aerodynamic cost)")
    parser.add_argument("--p1-root", default=P1_ROOT)
    parser.add_argument("--output", default=None)
    parser.add_argument("--seeds", default="", help="comma separated model seeds (default: all five)")
    parser.add_argument("--legacy", action="store_true", help="also reproduce the CMTE#1 M1 control row")
    parser.add_argument("--query-size", type=int, default=32)
    return parser.parse_args(argv)


def main(argv=None):
    args = _parse_argv(sys.argv[1:] if argv is None else argv)
    seeds = tuple(int(part) for part in args.seeds.split(",") if part.strip())
    if not seeds:
        seeds = contract.MODEL_SEEDS
    output = args.output or os.path.join(REPO_ROOT, "results", "cmte2", "s1", "s1_report.json")
    report_dir = os.path.dirname(os.path.abspath(output))
    os.makedirs(report_dir, exist_ok=True)

    def progress(message):
        print("[s1] %s" % message, flush=True)

    payload = s1.run_s1(
        p1_root=args.p1_root,
        seeds=seeds,
        query_size=args.query_size,
        progress=progress,
    )
    digest = s1.write_report(payload, output)
    summary = payload["summary"]
    progress("experts: jt %.4e maml %.4e fused %.4e (maml/jt %.2fx)"
             % (summary["experts"]["jt_mse"], summary["experts"]["maml_mse"],
                summary["experts"]["fused_mse"], summary["experts"]["maml_over_jt_error_ratio"]))
    progress("lambda: best %s (%s) mse %.4e ; legacy rule %.4e"
             % (summary["best_lambda_key"], summary["best_lambda_base"],
                summary["best_lambda_mean_task_mse"], summary["legacy_cmte1_rule"]["mean_task_mse"]))
    progress("wrote %s sha256 %s" % (output, digest))
    if args.legacy:
        legacy = s1.legacy_reproduction(p1_root=args.p1_root)
        legacy_path = os.path.join(report_dir, "s1_legacy.json")
        legacy_digest = s1.write_report(legacy, legacy_path)
        progress("legacy jt %.4e maml %.4e fused %.4e maml_wins %d (sha256 %s)"
                 % (legacy["mean_task_mse_jt"], legacy["mean_task_mse_maml"],
                    legacy["mean_task_mse_fused"], legacy["maml_wins"], legacy_digest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
