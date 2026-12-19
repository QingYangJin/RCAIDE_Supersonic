# -*- coding: utf-8 -*-
"""P6 B-line targeted S4_14 probe (v0.3, transport_p6 copy = identical metadata to P5 v0.3).

Reads validation/p6_b_targeted_r4.csv; one job = one (S4_14, N00x) design.
Writes summary.json + points.json into --out (must be under validation/p6_b_runs).
Does not touch transport/ (P5) or C-line files.
"""
import os
for key in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS'):
    os.environ[key] = '1'
import argparse, csv
from pathlib import Path
import numpy as np
from design import ROOT, read, T, X, values, verify
from backend import setup
from collect import metadata, write
from evaluate import evaluate
from p5_probe import trace_segment


def targeted_designs():
    with (ROOT / 'validation' / 'p6_b_targeted_r4.csv').open(encoding='utf-8-sig', newline='') as f:
        return {r['design_id']: r for r in csv.DictReader(f)}


def run(task_id, design_id, out):
    verify()
    row = next(r for r in read('tasks') if r['task_id'] == task_id and r['split'] == 'source')
    designs = targeted_designs()
    x = values(designs[design_id], X)
    out.mkdir(parents=True, exist_ok=False)
    g = setup(out)
    original = g.extract; fix = g.fix_mass; areas = []
    def save_area(an, oew):
        areas.append(float(an['cruise'].vehicle.reference_area)); return fix(an, oew)
    g.fix_mass = save_area
    history = []
    def capture(result):
        recs = original(result)
        points = [z for r, s in zip(recs, result.segments, strict=True) for z in trace_segment(r, s, areas[-1])]
        history.append(points); return recs
    g.extract = capture
    record = evaluate(g, values(row, T), x)
    obj = dict(task_id=task_id, design_id=design_id, metadata=metadata(), record=record,
               peaks=[max(rr, key=lambda r: r['throttle']) for rr in history])
    write(out / 'summary.json', obj); write(out / 'points.json', history)
    print(task_id, design_id, record['outcome'], record['failure_codes'], obj['peaks'][-1:] or record.get('traceback'))
    if record['outcome'] != 'SOLVED': raise SystemExit(1)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--task', required=True); p.add_argument('--design', required=True)
    p.add_argument('--out', required=True, type=Path)
    a = p.parse_args(); run(a.task, a.design, a.out)