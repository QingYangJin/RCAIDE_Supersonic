"""Parallel probe runner for P4 4a (one isolated collect.py process per job)."""
import os, sys, json, time, subprocess, argparse, hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

ROOT = Path(__file__).resolve().parent
PY = sys.executable

def run_job(job, folder, logdir):
    out = logdir / (job + ".out")
    err = logdir / (job + ".err")
    t0 = time.time()
    cmd = [PY, str(ROOT / "collect.py"), "--folder", str(folder), "--job", job, "--execute"]
    env = dict(os.environ)
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        env[k] = "1"
    env["MPLBACKEND"] = "Agg"
    env["PYTHONIOENCODING"] = "utf-8"
    with open(out, "w", encoding="utf-8") as fo, open(err, "w", encoding="utf-8") as fe:
        rc = subprocess.run(cmd, cwd=str(ROOT), stdout=fo, stderr=fe, env=env).returncode
    return job, rc, time.time() - t0

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--folder", type=Path, required=True)
    p.add_argument("--jobs-file", type=Path, required=True)
    p.add_argument("--workers", type=int, default=8)
    a = p.parse_args()
    jobs = [x.strip() for x in a.jobs_file.read_text().splitlines() if x.strip()]
    a.folder.mkdir(parents=True, exist_ok=True)
    logdir = a.folder / "_logs"
    logdir.mkdir(exist_ok=True)
    # Pre-create run.json once to avoid concurrent first-writer races (exclusive 'x' create)
    # between isolated collect.py workers; content is the exact collector metadata.
    from collect import metadata
    info = a.folder / "run.json"
    if not info.exists():
        info.write_text(json.dumps(metadata(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        if json.loads(info.read_text(encoding="utf-8")) != metadata():
            raise SystemExit("Different environment or model in existing run.json")
    todo = [j for j in jobs if not (a.folder / (j + ".json")).exists()]
    print("jobs", len(jobs), "todo", len(todo), "workers", a.workers, flush=True)
    done = 0; t0 = time.time(); results = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(run_job, j, a.folder, logdir): j for j in todo}
        for f in as_completed(futs):
            try:
                job, rc, dt = f.result()
            except Exception as e:
                print("FAIL", e, flush=True); continue
            done += 1; results.append((job, rc, round(dt, 1)))
            print("done", done, "/", len(todo), job, "rc", rc, "dt", round(dt, 1), "elapsed", round(time.time() - t0, 1), flush=True)
    ok = sum(1 for _, rc, _ in results if rc == 0)
    print("SUMMARY ok", ok, "/", len(todo), "wall_s", round(time.time() - t0, 1), flush=True)
    (a.folder / "_runner_summary.json").write_text(json.dumps(dict(ok=ok, total=len(todo), results=results, wall_s=time.time() - t0), indent=1))
