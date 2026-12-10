# -*- coding: utf-8 -*-
"""B2 固定并发调度器：并发恒定，仅当内存低于硬阈值时暂停启动新作业（不中止已在跑的）。

用法:
  python a3_run_jobs.py --jobs out/a3_jobs_gp.json --concurrency 8 [--min-free-gb 5]
jobs.json 格式: [{"name":"gp0_EI_li0", "args":["--kind","gp","--idx","0","--af","EI",...]}]
已存在且 ok=True 的输出会跳过；失败的会重试。
"""
import os, sys, json, time, subprocess, argparse, ctypes

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
SCRIPT = os.path.join(HERE, "a3_eval_all.py")
LOGDIR = os.path.join(HERE, "out", "_a3logs")


class _MS(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def avail_gb():
    """返回 (commit 剩余 GB, 内存负载%)。

    用 commit（pagefile 上限内剩余）而非物理可用内存做门槛：
    本机物理 avail 长期被系统缓存压到 <1GB，但 commit 仍有 10+ GB，
    用物理 avail 会把调度器永久卡在 PAUSE。
    """
    try:
        m = _MS()
        m.dwLength = ctypes.sizeof(_MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullAvailPageFile / 1073741824.0, int(m.dwMemoryLoad)
    except Exception:
        return 99.0, 0


def done_ok(out_path):
    try:
        with open(out_path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return bool(d.get("ok"))
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--retries", type=int, default=1)
    ap.add_argument("--max-hours", type=float, default=12.0)
    ap.add_argument("--min-free-gb", type=float, default=4.5)
    ap.add_argument("--resume-gb", type=float, default=7.0)
    a = ap.parse_args()

    with open(a.jobs, "r", encoding="utf-8") as f:
        jobs = json.load(f)
    os.makedirs(LOGDIR, exist_ok=True)

    env = dict(os.environ)
    env["MPLCONFIGDIR"] = "D:/RCAIDE/research/fsaf_reproduction/_mplcfg"
    env["MPLBACKEND"] = "Agg"
    env["PYTHONIOENCODING"] = "utf-8"
    env["OMP_NUM_THREADS"] = "1"

    pending = []
    for j in jobs:
        out = j["out"] if os.path.isabs(j["out"]) else os.path.join(HERE, j["out"])
        if done_ok(out):
            print("[skip] %s (already ok)" % j["name"], flush=True)
            continue
        pending.append(dict(j, _out=out, _tries=0))

    print("pending=%d concurrency=%d" % (len(pending), a.concurrency), flush=True)
    running = {}
    t_start = time.time()
    n_done = n_fail = 0
    cap = a.concurrency
    throttle = 0
    last_mem_check = 0.0

    def launch(j):
        cmd = [PY, SCRIPT] + [str(x) for x in j["args"]] + ["--out", j["_out"]]
        lg = open(os.path.join(LOGDIR, j["name"] + ".log"), "w", encoding="utf-8")
        p = subprocess.Popen(cmd, cwd=HERE, env=env, stdout=lg, stderr=subprocess.STDOUT)
        return p, lg

    while pending or running:
        now = time.time()
        if now - last_mem_check > 30.0:
            last_mem_check = now
            av, load = avail_gb()
            if av < a.min_free_gb:
                if cap != 0:
                    cap = 0
                    throttle += 1
                    print("[mem ] avail=%.1fGB load=%d%% -> PAUSE new launches" % (av, load), flush=True)
            else:
                if cap != a.concurrency:
                    cap = a.concurrency
                    print("[mem ] avail=%.1fGB load=%d%% -> RESUME cap=%d" % (av, load, cap), flush=True)
        while pending and len(running) < cap:
            j = pending.pop(0)
            p, lg = launch(j)
            running[p.pid] = (p, lg, j)
            print("[start] %s (pid=%d, %d running)" % (j["name"], p.pid, len(running)), flush=True)
        time.sleep(3.0)
        for pid in list(running.keys()):
            p, lg, j = running[pid]
            rc = p.poll()
            if rc is None:
                continue
            lg.close()
            del running[pid]
            ok = done_ok(j["_out"])
            if ok:
                n_done += 1
                print("[done ] %s rc=%s ok=%s (%.0fs elapsed)" % (
                    j["name"], rc, ok, time.time() - t_start), flush=True)
            else:
                n_fail += 1
                j["_tries"] += 1
                if j["_tries"] <= a.retries:
                    print("[retry] %s rc=%s (try %d)" % (j["name"], rc, j["_tries"]), flush=True)
                    pending.append(j)
                else:
                    print("[FAIL ] %s rc=%s" % (j["name"], rc), flush=True)
        if (time.time() - t_start) / 3600.0 > a.max_hours:
            print("[timeout] max-hours reached, killing running", flush=True)
            for pid, (p, lg, j) in list(running.items()):
                try:
                    p.terminate()
                except Exception:
                    pass
            break

    print("ALL DONE done=%d fail=%d throttle_events=%d elapsed=%.0fs" % (
        n_done, n_fail, throttle, time.time() - t_start), flush=True)


if __name__ == "__main__":
    main()