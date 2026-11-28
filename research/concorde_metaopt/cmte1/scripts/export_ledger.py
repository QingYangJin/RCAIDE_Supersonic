"""CLI: export a portable, verifiable copy of the CMTE1 global ledger.

The raw hash-chained ledger grows to hundreds of megabytes, which is beyond
what a repository should carry.  This script writes the delivery form instead:
  ledger_summary.json   counters, per-stage charge, chain head, row count,
                        per-stage row counts and the sealed shard anchors
  ledger_tail.jsonl.gz  gzip of the full chain, byte-for-byte reproducible
Anyone can gunzip the tail, replay it and re-derive every number in the
summary, including the SHA-256 chain head.

Usage (from the worktree root, with the RCAIDE conda python):
    python research/concorde_metaopt/cmte1/scripts/export_ledger.py
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")
LEDGER_DIR = os.path.join(RESULTS, "ledger")


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def main(argv):
    source = os.path.join(LEDGER_DIR, "ledger.jsonl")
    rows = 0
    charged = {}
    stage_rows = {}
    counters = {}
    last_hash = None
    shard_anchors = []
    shard_dir = os.path.join(LEDGER_DIR, "shards")
    if os.path.isdir(shard_dir):
        for name in sorted(os.listdir(shard_dir)):
            if not name.endswith(".json"):
                continue
            with open(os.path.join(shard_dir, name), "r", encoding="utf-8") as handle:
                shard = json.load(handle)
            shard_anchors.append({"file": name, "index": shard.get("index"), "rows": shard.get("rows"),
                                  "bytes": shard.get("bytes"), "sha256": shard.get("sha256")})
    with open(source, "r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            rows += 1
            last_hash = row.get("_hash")
            stage = row.get("stage") or ""
            if row.get("_kind") == "reserve":
                charged[stage] = charged.get(stage, 0) + int(row.get("n") or 0)
            if stage:
                stage_rows[stage] = stage_rows.get(stage, 0) + 1
            if row.get("_kind") == "settle":
                for name, value in (row.get("counters") or {}).items():
                    counters[name] = counters.get(name, 0) + int(value)
    total = sum(charged.values())
    summary = {
        "schema": "cmte1.ledger_export.v1",
        "source": "results/cmte1/ledger/ledger.jsonl",
        "rows": rows,
        "chain_head_sha256": last_hash,
        "total_charged": total,
        "campaign_cap": 100000,
        "per_stage_charged": charged,
        "per_stage_rows": stage_rows,
        "counters": counters,
        "shards": shard_anchors,
        "n_shards": len(shard_anchors),
    }
    _write_json(os.path.join(LEDGER_DIR, "ledger_summary.json"), summary)
    gz_path = os.path.join(LEDGER_DIR, "ledger_tail.jsonl.gz")
    with open(source, "rb") as src, gzip.open(gz_path, "wb", compresslevel=9) as dst:
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            dst.write(chunk)
    digest = hashlib.sha256()
    with open(gz_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    summary["gzip_sha256"] = digest.hexdigest()
    summary["gzip_bytes"] = os.path.getsize(gz_path)
    _write_json(os.path.join(LEDGER_DIR, "ledger_summary.json"), summary)
    print("[ledger] rows=%d charged=%d head=%s gz=%.1f MB" % (rows, total, last_hash, summary["gzip_bytes"] / 1048576.0), flush=True)


if __name__ == "__main__":
    main(sys.argv)
