"""CMTE2 unified evaluation ledger.

One ledger owns every charged aerodynamic attempt of the CMTE2 round. The rule
from issue #18 sections 5 and 6 is unchanged from CMTE#1: a solve is registered
*before* it starts and settled even when it throws, so reserve() charges first and
the caller settles the reservation in a finally block. CMTE#1 budget is read-only
and is never mixed into this ledger.

Accounting model
----------------
* evaluation_attempts_charged -- the campaign-wide 100,000 independent cap. It is
  incremented by reserve() and never decremented, so a crash cannot refund budget.
* fresh_solver_evaluations -- attempts that actually reached the VLM solver.
* cache_hits -- attempts answered from the process cache (zero solver cost, but
  still recorded and still counted in evaluation_attempts_charged).

Every row is appended to ledger.jsonl immediately and flushed, and the file is
sealed into an immutable shard descriptor every SHARD_EVERY rows with a SHA-256
chain, so a rewritten history is detectable.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Dict, List, Mapping, Optional

from research.concorde_metaopt.cmte2 import contract

SCHEMA = "cmte2.ledger.v1"
SHARD_EVERY = 500


class StageBudgetExceeded(RuntimeError):
    """Raised before a solve that would break a stage or campaign cap."""

    def __init__(self, stage: str, stage_cap: int, stage_used: int, total_cap: int, total_used: int) -> None:
        super().__init__(
            "budget exceeded for stage %s: used %d/%d (campaign %d/%d)"
            % (stage, stage_used, stage_cap, total_used, total_cap)
        )
        self.stage = stage
        self.stage_cap = stage_cap
        self.stage_used = stage_used
        self.total_cap = total_cap
        self.total_used = total_used


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _json_line(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)


class CMTE2Ledger:
    """Charged-attempt ledger with stage caps and a hash-chained shard log."""

    def __init__(
        self,
        root_dir: str,
        *,
        stage_caps: Optional[Mapping[str, int]] = None,
        total_cap: int = contract.TOTAL_BUDGET,
        shard_every: int = SHARD_EVERY,
        resume: bool = True,
    ) -> None:
        self.root_dir = os.path.abspath(root_dir)
        os.makedirs(self.root_dir, exist_ok=True)
        self.stage_caps: Dict[str, int] = {
            str(k): int(v) for k, v in (stage_caps or contract.STAGE_BUDGETS).items()
        }
        missing = set(contract.STAGE_BUDGETS) - set(self.stage_caps)
        if missing:
            raise ValueError("stage caps missing for %s" % sorted(missing))
        self.total_cap = int(total_cap)
        self.shard_every = int(shard_every)

        self.ledger_path = os.path.join(self.root_dir, "ledger.jsonl")
        self.shard_dir = os.path.join(self.root_dir, "shards")
        os.makedirs(self.shard_dir, exist_ok=True)

        self.counters: Dict[str, int] = {name: 0 for name in contract.LEDGER_COUNTERS}
        self.per_stage_charged: Dict[str, int] = {name: 0 for name in self.stage_caps}
        self.wall_seconds: Dict[str, float] = {name: 0.0 for name in contract.WALL_COUNTERS}
        self.rows = 0
        self.last_hash = "0" * 64
        self._shard_index = 0
        if resume and os.path.exists(self.ledger_path):
            self._replay()

    # -- persistence ------------------------------------------------------
    def _replay(self) -> None:
        with open(self.ledger_path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                self.last_hash = row.get("_hash", self.last_hash)
                self.rows += 1
                stage = row.get("stage")
                if row.get("_kind") == "reserve" and stage in self.per_stage_charged:
                    # A reserve row carries the whole batch it charged, so replay must
                    # restore the batch size rather than assume one attempt per row.
                    count = int(row.get("n", 1))
                    self.per_stage_charged[stage] += count
                    self.counters["evaluation_attempts_charged"] += count
                elif row.get("_kind") == "settle":
                    for name, value in (row.get("counters") or {}).items():
                        if name in self.counters:
                            self.counters[name] += int(value)
                    for name, value in (row.get("wall_seconds") or {}).items():
                        if name in self.wall_seconds:
                            self.wall_seconds[name] += float(value)
        self._shard_index = self.rows // self.shard_every

    def _append(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        body = dict(payload)
        body["_ts"] = time.time()
        body["_prev"] = self.last_hash
        digest = _sha256_bytes(_json_line(body).encode("utf-8"))
        body["_hash"] = digest
        with open(self.ledger_path, "a", encoding="utf-8") as handle:
            handle.write(_json_line(body) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self.last_hash = digest
        self.rows += 1
        if self.rows % self.shard_every == 0:
            self._seal_shard()
        return body

    def _seal_shard(self) -> Optional[str]:
        if not os.path.exists(self.ledger_path):
            return None
        with open(self.ledger_path, "rb") as handle:
            payload = handle.read()
        digest = _sha256_bytes(payload)
        self._shard_index += 1
        path = os.path.join(
            self.shard_dir, "shard_%04d_%s.json" % (self._shard_index, digest[:12])
        )
        if os.path.exists(path):
            return path
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "schema": "cmte2.ledger.shard.v1",
                    "index": self._shard_index,
                    "rows": self.rows,
                    "bytes": len(payload),
                    "sha256": digest,
                    "sealed_at": time.time(),
                },
                handle,
                ensure_ascii=False,
                indent=1,
            )
        return path

    # -- budget -----------------------------------------------------------
    def remaining(self, stage: Optional[str] = None) -> int:
        if stage is not None:
            return self.stage_caps[stage] - self.per_stage_charged[stage]
        return self.total_cap - self.counters["evaluation_attempts_charged"]

    def reserve(self, stage: str, *, n: int = 1, note: str = "") -> int:
        """Charge the campaign budget *before* the solve; never refund."""
        if stage not in self.stage_caps:
            raise KeyError("unknown stage %r" % (stage,))
        n = int(n)
        if n <= 0:
            raise ValueError("reserve count must be positive")
        used = self.per_stage_charged[stage]
        capped = self.counters["evaluation_attempts_charged"]
        if used + n > self.stage_caps[stage] or capped + n > self.total_cap:
            raise StageBudgetExceeded(
                stage, self.stage_caps[stage], used, self.total_cap, capped
            )
        self.per_stage_charged[stage] = used + n
        self.counters["evaluation_attempts_charged"] = capped + n
        self._append(
            {
                "_kind": "reserve",
                "stage": stage,
                "n": n,
                "note": str(note),
                "stage_used_after": self.per_stage_charged[stage],
                "total_used_after": self.counters["evaluation_attempts_charged"],
            }
        )
        return self.counters["evaluation_attempts_charged"]

    def settle(
        self,
        *,
        stage: str,
        record: Mapping[str, Any],
        counters: Optional[Mapping[str, int]] = None,
        wall_seconds: Optional[Mapping[str, float]] = None,
        outcome: str = "VALID",
    ) -> Dict[str, Any]:
        """Record the finished attempt and fold its counters into the ledger."""
        increments = dict(counters or {})
        walls = dict(wall_seconds or {})
        for name in increments:
            if name == "evaluation_attempts_charged":
                raise KeyError("evaluation_attempts_charged is owned by reserve()")
            if name not in self.counters:
                raise KeyError("unknown ledger counter %r" % (name,))
        for name, value in increments.items():
            self.counters[name] += int(value)
        for name, value in walls.items():
            if name not in self.wall_seconds:
                raise KeyError("unknown wall clock bucket %r" % (name,))
            self.wall_seconds[name] += float(value)
        return self._append(
            {
                "_kind": "settle",
                "stage": stage,
                "outcome": outcome,
                "counters": increments,
                "wall_seconds": walls,
                "record": dict(record),
            }
        )

    # -- reporting --------------------------------------------------------
    def summary(self) -> Dict[str, Any]:
        charged = self.counters["evaluation_attempts_charged"]
        return {
            "schema": SCHEMA,
            "rows": self.rows,
            "stage_caps": dict(self.stage_caps),
            "stage_used": dict(self.per_stage_charged),
            "stage_remaining": {
                name: self.stage_caps[name] - self.per_stage_charged[name]
                for name in self.stage_caps
            },
            "total_cap": self.total_cap,
            "total_used": charged,
            "total_remaining": self.total_cap - charged,
            "counters": dict(self.counters),
            "wall_seconds": {k: round(v, 3) for k, v in self.wall_seconds.items()},
            "last_hash": self.last_hash,
        }

    def assert_consistent(self) -> Dict[str, Any]:
        """The budget identity every stage formula must satisfy."""
        problems: List[str] = []
        charged = self.counters["evaluation_attempts_charged"]
        stage_sum = sum(self.per_stage_charged.values())
        if stage_sum != charged:
            problems.append("stage sum %d != charged %d" % (stage_sum, charged))
        for name, cap in self.stage_caps.items():
            if self.per_stage_charged[name] > cap:
                problems.append(
                    "stage %s over cap: %d > %d"
                    % (name, self.per_stage_charged[name], cap)
                )
        if charged > self.total_cap:
            problems.append("campaign over cap: %d > %d" % (charged, self.total_cap))
        budget = contract.validate_budget_report()
        if not budget["sum_ok"] or not budget["formulas_ok"]:
            problems.append("contract budget identity failed: %r" % (budget,))
        if problems:
            raise AssertionError("; ".join(problems))
        return {
            "charged": charged,
            "stage_sum": stage_sum,
            "campaign_cap": self.total_cap,
            "problems": [],
        }

