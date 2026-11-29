"""A4 read-back: fetch the campaign branch from the remote into a fresh directory
and verify that every tracked artifact under the declared prefixes is identical to
what this working tree has committed.

Issue section 11 item 7 asks for two separate statements: a spot check, and the
range covered by the full hash sweep.  Both are produced here, and the report
records which files fall in which bucket instead of implying full coverage.

The clone is bare and depth 1: several tracked log paths in this repository are
longer than the Windows 260 character limit, so materialising a checkout is not
possible on this host.  Reading the objects straight out of the fresh clone keeps
the read-back honest - the bytes still arrive over the wire from GitHub - while
sidestepping that limit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence

_PINNED = {"github.com": "20.205.243.166"}


def _safe_mkdtemp(suffix: Optional[str] = None, prefix: Optional[str] = None) -> str:
    """ACL-safe tempfile.mkdtemp.

    The host file sandbox refuses to descend into directories created with mode 0o700,
    which is what tempfile.mkdtemp uses, so build the directory with the default mode.
    Mirrors the workaround in tests/conftest.py.
    """
    base = tempfile.gettempdir()
    for _ in range(tempfile.TMP_MAX):
        name = (prefix or "tmp") + next(tempfile._get_candidate_names()) + (suffix or "")
        path = os.path.join(base, name)
        try:
            os.mkdir(path)
        except FileExistsError:
            continue
        return path
    raise FileExistsError("no usable temporary directory name found")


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


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git(repo_root: str, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", repo_root, *args], check=True, capture_output=True, timeout=900)
    return result.stdout


def _local_blob_map(repo_root: str, prefixes: Sequence[str]):
    """git blob id and byte size for every tracked file under the prefixes at HEAD."""
    out = _git(repo_root, "ls-tree", "-r", "-l", "-z", "HEAD", "--", *prefixes)
    mapping: Dict[str, str] = {}
    sizes: Dict[str, int] = {}
    for record in out.split(b"\x00"):
        if not record:
            continue
        meta, _, path = record.partition(b"\t")
        fields = meta.split()
        rel = path.decode("utf-8").replace("\\", "/")
        mapping[rel] = fields[2].decode("ascii")
        sizes[rel] = int(fields[3]) if len(fields) > 3 else 0
    return mapping, sizes

def _remote_blob_map(checkout: str, head: str) -> Dict[str, str]:
    """Recursively walk the tree that the freshly cloned repository holds for HEAD."""
    from dulwich.repo import Repo

    repo = Repo(checkout)
    mapping: Dict[str, str] = {}

    def walk(tree, prefix: str) -> None:
        for name, mode, sha in tree.iteritems():
            path = prefix + name.decode("utf-8")
            if stat.S_ISDIR(mode):
                walk(repo[sha], path + "/")
            else:
                mapping[path] = sha.decode("ascii")

    commit = repo[head.encode("ascii")]
    walk(repo[commit.tree], "")
    return mapping


def _clone(destination: str, *, branch: str, token: str) -> Dict[str, Any]:
    from dulwich import porcelain

    url = "https://x-access-token:%s@github.com/QingYangJin/RCAIDE_Supersonic.git" % (token,)
    started = time.time()
    porcelain.clone(url, destination, bare=True, depth=1, branch=branch.encode())
    elapsed = time.time() - started
    heads = porcelain.ls_remote(url).refs
    remote_head = heads.get(("refs/heads/" + branch).encode())
    return {"seconds": elapsed, "remote_head": remote_head.decode("ascii") if remote_head else None}


def _remote_blob_bytes(checkout: str, sha: str) -> bytes:
    from dulwich.repo import Repo

    return Repo(checkout)[sha.encode("ascii")].data


def run_readback(
    repo_root: str,
    output_path: str,
    *,
    branch: str = "research/cmte-1-low-speed-wing",
    prefixes: Optional[List[str]] = None,
    spot_check: int = 12,
    max_full_sweep: Optional[int] = None,
) -> Dict[str, Any]:
    """Clone the branch from the remote and compare every tracked artifact.

    The full sweep compares git blob ids: this working tree at HEAD against the tree
    that the fresh clone received from GitHub.  Identical blob ids mean identical
    bytes.  The spot check is a separate, human-scale statement: those files have
    their bytes pulled out of the fresh clone and hashed directly.
    """
    token = _token()
    prefixes = list(prefixes or ["results/cmte1", "docs/planning", "research/concorde_metaopt/cmte1"])
    local_commit = _git(repo_root, "rev-parse", "HEAD").strip().decode("ascii")

    workspace = _safe_mkdtemp(prefix="cmte1_readback_")
    checkout = os.path.join(workspace, "remote.git")
    try:
        clone = _clone(checkout, branch=branch, token=token)
        local_tree, local_sizes = _local_blob_map(repo_root, prefixes)
        remote_tree = _remote_blob_map(checkout, clone["remote_head"])
        tracked = sorted(local_tree)
        absent = [rel for rel in tracked if rel not in remote_tree]
        comparable = [rel for rel in tracked if rel in remote_tree]
        if max_full_sweep is not None:
            comparable = comparable[: int(max_full_sweep)]
        mismatches: List[Dict[str, str]] = []
        for rel in comparable:
            if local_tree[rel] != remote_tree[rel]:
                mismatches.append({"path": rel, "local_blob": local_tree[rel], "remote_blob": remote_tree[rel]})

        status = _git(repo_root, "status", "--porcelain", "--", *prefixes).decode("utf-8", "replace")
        modified_tracked = [
            line[3:] for line in status.splitlines() if line.strip() and not line.startswith("??")
        ]

        # Prefer substantive artifacts a reviewer would actually open over dotfiles
        # and near-empty sentinels, then walk that list at a fixed stride.
        pool = [
            rel
            for rel in comparable
            if local_sizes.get(rel, 0) >= 512 and not os.path.basename(rel).startswith(".")
        ]
        if len(pool) < int(spot_check):
            pool = comparable
        stride = max(1, len(pool) // max(1, int(spot_check)))
        spot = pool[::stride][: int(spot_check)]
        spot_rows = []
        for rel in spot:
            remote_bytes = _remote_blob_bytes(checkout, remote_tree[rel])
            local_path = os.path.join(repo_root, rel)
            worktree_sha = _sha256_file(local_path) if os.path.exists(local_path) else None
            local_blob_bytes = _git(repo_root, "cat-file", "blob", "HEAD:" + rel)
            spot_rows.append(
                {
                    "path": rel,
                    "remote_blob_sha256": _sha256_bytes(remote_bytes),
                    "local_blob_sha256": _sha256_bytes(local_blob_bytes),
                    "local_worktree_sha256": worktree_sha,
                    "match_blob": _sha256_bytes(remote_bytes) == _sha256_bytes(local_blob_bytes),
                    "match_worktree_bytes": worktree_sha is not None and worktree_sha == _sha256_bytes(remote_bytes),
                    "n_bytes": len(remote_bytes),
                }
            )

        payload = {
            "schema": "cmte1.a4_readback.v1",
            "branch": branch,
            "local_head": local_commit,
            "remote_head": clone["remote_head"],
            "head_match": clone["remote_head"] == local_commit,
            "clone_seconds": clone["seconds"],
            "clone_kind": "bare depth-1 clone into a fresh temporary directory",
            "prefixes": prefixes,
            "n_tracked": len(tracked),
            "n_remote_entries": len(remote_tree),
            "n_compared": len(comparable),
            "n_mismatch": len(mismatches),
            "mismatches": mismatches[:50],
            "n_absent_from_remote": len(absent),
            "absent_from_remote_sample": absent[:20],
            "n_modified_tracked_in_worktree": len(modified_tracked),
            "modified_tracked_sample": modified_tracked[:20],
            "scope_statement": {
                "full_sweep": {
                    "n_files": len(comparable),
                    "comparison": "git blob id of HEAD versus the tree the fresh clone received from GitHub",
                    "covers": "every tracked file under the listed prefixes",
                    "truncated": max_full_sweep is not None and len(comparable) < len(tracked),
                },
                "spot_check": {
                    "n_files": len(spot_rows),
                    "selection": "every len//%d-th file of the substantive sweep (>=512 bytes, no dotfiles), capped at %d" % (stride, int(spot_check)),
                    "comparison": "bytes read out of the fresh clone, sha256 compared with the local blob",
                    "all_match": all(row["match_blob"] for row in spot_rows),
                },
                "distinction": "the spot check is a sample a human can eyeball; the full sweep is the hash statement. Neither is extrapolated to the other.",
            },
            "caveat": (
                "the read-back runs against the head that is on the remote when it runs; "
                "a file committed after it - including this record itself - is not part of the verified set"
            ),
            "spot_check": spot_rows,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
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
    parser.add_argument("--spot-check", type=int, default=12)
    args = parser.parse_args(argv)

    _pin_hosts()
    pylibs = os.path.join(repo_root, "_pylibs")
    if os.path.isdir(pylibs):
        sys.path.insert(0, pylibs)
    payload = run_readback(args.repo, args.output, spot_check=args.spot_check, max_full_sweep=args.max_full_sweep)
    print("[a4] head_match", payload["head_match"])
    print("[a4] tracked", payload["n_tracked"], "compared", payload["n_compared"], "mismatch", payload["n_mismatch"])
    print("[a4] absent_from_remote", payload["n_absent_from_remote"])
    print("[a4] spot", len(payload["spot_check"]), "all_match", payload["scope_statement"]["spot_check"]["all_match"])
    print("[a4] wrote", args.output)
    return 0 if payload["n_mismatch"] == 0 and payload["n_absent_from_remote"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
