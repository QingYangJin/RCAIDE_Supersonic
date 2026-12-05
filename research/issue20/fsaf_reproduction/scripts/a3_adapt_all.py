# -*- coding: utf-8 -*-
"""A3 FSAF 5-shot 适配批处理：对 GP 八格 + 黑盒五函数逐格跑 metaAdapt(iter=5)。

串行 subprocess 调用 a3_adapt.py（每格独立进程，避免 gym register 全局态串味）。
结果登记 out/a3_adapt_<kind><idx>.json；已完成的自动跳过。
"""
import os, sys, time, json, subprocess, argparse

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
SCRIPT = os.path.join(HERE, "a3_adapt.py")
GP_N, BB_N = 8, 5


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="2026-12-05-15-09-43")
    ap.add_argument("--best-iter", type=int, default=710)
    ap.add_argument("--shot-step", type=int, default=5)
    ap.add_argument("--kinds", default="gp,bb")
    ap.add_argument("--force", type=int, default=0)
    ap.add_argument("--suffix", default="",
                    help="隔离用后缀（如 _b1000）；正式 710 档必须为空")
    a = ap.parse_args()

    env = dict(os.environ)
    env["MPLBACKEND"] = "Agg"
    env["MPLCONFIGDIR"] = os.path.join(HERE, "_mplcfg")
    env["PYTHONIOENCODING"] = "utf-8"

    tasks = []
    if "gp" in a.kinds.split(","):
        tasks += [("gp", i) for i in range(GP_N)]
    if "bb" in a.kinds.split(","):
        tasks += [("bb", i) for i in range(BB_N)]

    print("[adapt] %d tasks best_iter=%d shot_step=%d suffix=%r" % (len(tasks), a.best_iter, a.shot_step, a.suffix), flush=True)
    t_all = time.time()
    fails = []
    for kind, idx in tasks:
        out = os.path.join(HERE, "out", "a3_adapt_%s%d%s.json" % (kind, idx, a.suffix))
        cmd = [PY, SCRIPT, "--kind", kind, "--idx", str(idx), "--model", a.model,
               "--best-iter", str(a.best_iter), "--shot-step", str(a.shot_step),
               "--out", out, "--force", str(a.force), "--suffix", a.suffix]
        t0 = time.time()
        p = subprocess.run(cmd, cwd=HERE, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        tail = p.stdout.decode("utf-8", "replace").strip().splitlines()
        msg = tail[-1] if tail else "(no output)"
        print("[%s] %s idx=%d rc=%d wall=%.0fs | %s" % (
            "done" if p.returncode == 0 else "FAIL", kind, idx, p.returncode,
            time.time() - t0, msg[-160:]), flush=True)
        if p.returncode != 0:
            fails.append((kind, idx, p.returncode))
    print("[ALL %s] total=%.0fs fails=%d %s" % (
        "DONE" if not fails else "PARTIAL", time.time() - t_all, len(fails), fails), flush=True)
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
