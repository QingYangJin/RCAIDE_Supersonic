# -*- coding: utf-8 -*-
"""收尾链（不推送）：轨迹导出 -> 清单 -> 统计 -> 自检 -> 回执草稿 -> 报告。"""
import subprocess, os, sys, io, time

HERE = r"D:/RCAIDE/research/fsaf_reproduction"
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", MPLBACKEND="Agg",
           MPLCONFIGDIR=os.path.join(HERE, "_mplcfg"), OMP_NUM_THREADS="1")
LOG = os.path.join(HERE, "_b2finalize_chain.log")

STEPS = [
    ("b2_traj_export.py", "traj"),
    ("b2_manifest.py", "mani"),
    ("b2_runstats.py", "runstats"),
    ("b1_config_export.py", "b1cfg"),
    ("b1_figcheck.py", "b1chk"),
    ("b2_figcheck.py", "figchk"),
    ("b2_budget.py", "budget"),
    ("b2_ledger.py", "ledger"),
    ("b2_provenance.py", "prov"),
    ("b2_failures.py", "failures"),
    ("b_remaining.py", "remaining"),
    ("mk_b2_receipt.py", "receipt"),
    ("b2_facts.py", "facts"),
    ("b_deliver_index.py", "deliver"),
    ("b_report.py", "report"),
]


def log(m):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), m)
    print(line, flush=True)
    with io.open(LOG, "a", encoding="utf-8") as f:
        f.write(line + chr(10))


def run(script, tag):
    lg = os.path.join(HERE, "_b2f_%s.log" % tag)
    with io.open(lg, "w", encoding="utf-8") as f:
        rc = subprocess.call([PY, "-u", os.path.join(HERE, script)], cwd=HERE,
                             env=ENV, stdout=f, stderr=subprocess.STDOUT)
    tail = ""
    try:
        tail = io.open(lg, encoding="utf-8", errors="replace").read().strip().split(chr(10))[-2:]
        tail = " | ".join(tail)
    except Exception:
        pass
    log("%-22s rc=%d  %s" % (script, rc, tail[:220]))
    return rc


def main():
    log("===== finalize chain start =====")
    rcs = []
    for s, t in STEPS:
        if not os.path.exists(os.path.join(HERE, s)):
            log("skip %s (missing)" % s)
            continue
        rcs.append((s, run(s, t)))
    log("===== summary =====")
    for s, rc in rcs:
        log("  %s -> %d" % (s, rc))
    okn = sum(1 for _, rc in rcs if rc == 0)
    log("ok %d / %d" % (okn, len(rcs)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
