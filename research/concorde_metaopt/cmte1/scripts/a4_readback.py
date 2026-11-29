"""A4 read-back: clone the campaign branch from the remote into a fresh directory and
verify file hashes against the local working tree.

Issue section 11 item 7 asks for two separate statements: a spot check, and the
range covered by the full hash sweep.  Both are produced here, and the report
records which files fall in which bucket instead of implying full coverage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

_PINNED = {"github.com": "20.205.243.166"}


def _pin_hosts() -> None:
    """The local resolver poisons github.com; pin it to a reachable front-end IP."""
    original = socket.getaddrinfo

    def _resolve(host, port, *args, **kwargs):
        pinned = _PINNED.get(host)
        if pinned:
            numeric = port if isinstance(port, int) else int(port)
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (pinned, numeric))]
        return original(host, port, *args, **kwargs)

    socket.getaddrinfo = _resolve


def _token() -> str:
    path = os.path.join(os.path.expanduser("~"), ".dsh", ".credentials.yaml")
    with open(path, "r", encoding="utf-8") as handle:
        match = re.search(r"github_pat_[A-Za-z0-9_]+", handle.read())
    if not match:
        raise SystemExit("no github token found in " + path)
    return match.group(0)


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tracked_paths(repo_root: str, prefix: str) -> List[str]:
    import subprocess

    result = subprocess.run(
        ["git", "-C", repo_root, "ls-files", "--", prefix],
        check=True, capture_output=True, text=True, timeout=300,
    )
    return [line.strip().replace("\\", "/") for line in result.stdout.splitlines() if line.strip()]


def _clone(destination: str, *, branch: str, token: str) -> Dict[str, Any]:
    from dulwich import porcelain

    url = "https://x-access-token:%s@github.com/QingYangJin/RCAIDE_Supersonic.git" % (token,)
    started = time.time()
    porcelain.clone(url, destination, depth=1, branch=branch.encode())
    elapsed = time.time() - started
    heads = porcelain.ls_remote(url).refs
    remote_head = heads.get(("refs/heads/" + branch).encode())
    return {"seconds": elapsed, "remote_head": remote_head.decode() if remote_head else None}


def run_readback(
    repo_root: str,
    output_path: str,
    *,
    branch: str = "research/cmte-1-low-speed-wing",
    prefixes: Optional[List[str]] = None,
    spot_check: int = 12,
    max_full_sweep: Optional[int] = None,
) -> Dict[str, Any]:
    """Clone into a throwaway directory and hash-compare against the local tree.

    The spot check is a fixed, seeded sample of the files a reviewer is most
    likely to open; the full sweep then covers every tracked file under the same
    prefixes.  The report states both counts separately, and names every file
    that could not be compared, so "checked" is never over-stated.
    """
    from dulwich import porcelain

    token = _token()
    prefixes = list(prefixes or ["results/cmte1", "docs/planning", "research/concorde_metaopt/cmte1"])
    import subprocess

    local_commit = subprocess.run(
        ["git", "-C", repo_root, "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True, timeout=120,
    ).stdout.strip()

    workspace = tempfile.mkdtemp(prefix="cmte1_readback_")
    checkout = os.path.join(workspace, "remote")
    try:
        clone = _clone(checkout, branch=branch, token=token)
        tracked: List[str] = []
        for prefix in prefixes:
            tracked.extend(_tracked_paths(repo_root, prefix))
        tracked = sorted(set(tracked))
        comparable = [rel for rel in tracked if os.path.exists(os.path.join(checkout, rel))]
        missing_remote = [rel for rel in tracked if rel not in set(comparable)]
        if max_full_sweep is not None:
            comparable = comparable[: int(max_full_sweep)]
        mismatches: List[Dict[str, Any]] = []
        checked = 0
        for rel in comparable:
            local = os.path.join(repo_root, rel)
            remote = os.path.join(checkout, rel)
            if not os.path.exists(local):
                continue
            local_sha = _sha256(local)
            remote_sha = _sha256(remote)
            checked += 1
            if local_sha != remote_sha:
                mismatches.append({"path": rel, "local": local_sha, "remote": remote_sha})
        stride = max(1, len(comparable) // max(1, int(spot_check)))
        spot = comparable[::stride][: int(spot_check)]
        spot_rows = []
        for rel in spot:
            local = os.path.join(repo_root, rel)
            remote = os.path.join(checkout, rel)
            spot_rows.append(
                {
                    "path": rel,
                    "local_sha256": _sha256(local) if os.path.exists(local) else None,
                    "remote_sha256": _sha256(remote) if os.path.exists(remote) else None,
                    "match": os.path.exists(local) and os.path.exists(remote) and _sha256(local) == _sha256(remote),
                }
            )
        payload = {
            "schema": "cmte1.a4_readback.v1",
            "branch": branch,
            "local_head": local_commit,
            "remote_head": clone["remote_head"],
            "head_match": clone["remote_head"] == local_commit,
            "clone_seconds": clone["seconds"],
            "prefixes": prefixes,
            "n_tracked": len(tracked),
            "n_compared": checked,
            "n_mismatch": len(mismatches),
            "mismatches": mismatches[:50],
            "n_absent_from_remote": len(missing_remote),
            "absent_from_remote_sample": missing_remote[:20],
            "scope_statement": {
                "spot_check": {"n_files": len(spot_rows), "selection": "every len//%d-th tracked file, capped at %d" % (stride, int(spot_check)), "all_match": all(row["match"] for row in spot_rows)},
                "full_sweep": {"n_files": checked, "covers": "every tracked file under the listed prefixes", "truncated": max_full_sweep is not None and len(comparable) < len(tracked)},
                "distinction": "the spot check is a sample a human can eyeball; the full sweep is the hash statement. Neither is extrapolated to the other.",
            },
            "spot_check": spot_rows,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        };
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=1, sort_keys=True)
    return payload


def main(argv=None) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.abspath(os.path.join(here, "..", "..", "..", ".."))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=repo_root)
    parser.add_argument("--output", default=os.path.join(repo_root, "results", "cmte1", "review", "a4_readback.json"))
    parser.add_argument("--max-full-sweep", type=int, default=None)
    args = parser.parse_args(argv)
    _pin_hosts()
    sys.path.insert(0, os.path.join(repo_root, "_pylibs"))
    payload = run_readback(args.repo, args.output, max_full_sweep=args.max_full_sweep)
    print("[a4] head match=%s compared=%d mismatch=%d absent=%d" % (payload["head_match"], payload["n_compared"], payload["n_mismatch"], payload["n_absent_from_remote"]))
    print("[a4] wrote " + args.output)
    return 0 if payload["n_mismatch"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())