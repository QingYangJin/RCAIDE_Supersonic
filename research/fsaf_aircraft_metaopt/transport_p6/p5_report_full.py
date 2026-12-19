# -*- coding: utf-8 -*-
"""Full-pool (v0.2, 8x96) paired report: TC vs unconditional, Frozen vs Adapted."""
import argparse, copy, hashlib, json
from pathlib import Path
import numpy as np
import torch
from design import X, XB, T
from policy import Ensemble
from p5_train import full, rollout, sha, ROOT


def report(tc_path, fsaf_path):
    torch.set_num_threads(1)
    data, digest = full(Path('runs/source'), 1)
    out = dict(scope='v0.2 full pool: 8 source tasks x 96 fit designs (768); retrospective development only',
               source_sha=digest,
               feasible={k: int(np.isfinite(v[2]).sum()) for k, v in data.items()})
    shared = None
    for key, path in [('tc', tc_path), ('fsaf', fsaf_path)]:
        raw = path / 'latest.pt'
        checkpoint = torch.load(raw, map_location='cpu', weights_only=True)
        cfg = checkpoint['config']
        history = checkpoint['history']
        cs = hashlib.sha256(raw.read_bytes()).hexdigest()
        rec = json.loads((path / 'receipt.json').read_text())
        assert cfg['model'] == key and cfg['source_sha'] == digest, (key, 'config')
        assert all(sha(ROOT / k) == v for k, v in cfg['files'].items()), 'file hash mismatch'
        assert rec['checkpoint_sha256'] == cs, 'checkpoint sha mismatch'
        assert len(history) == 100, 'not 100 steps'
        rows = [(k, r) for h in history for k, r in h['tasks'].items()]
        prefixes = [(k, r['seed'], tuple(r['order'][:32])) for k, r in rows]
        if shared is not None:
            assert prefixes == shared, 'unpaired training prefixes'
        shared = prefixes
        model = Ensemble(8 if key == 'tc' else 0, features=5)
        target = copy.deepcopy(model).requires_grad_(False)
        model.load_state_dict(checkpoint['model'])
        target.load_state_dict(checkpoint['target'])
        stats = dict(sha256=cs, steps=len(history), episodes=len(rows), init=cfg['init'],
                     seconds=sum(h['step_seconds'] for h in history),
                     max_grad=max(h['grad'] for h in history),
                     last_grad=history[-1]['grad'],
                     encoder_delta=history[-1]['encoder_delta'],
                     train_feasible=sum(r['feasible'] for _, r in rows),
                     train_first_feasible_found=sum(1 for _, r in rows if r['first_feasible'] is not None),
                     train_best_kg=float(min(r['best_kg'] for _, r in rows if r['best_kg'] is not None)))
        for adapted in (False, True):
            changes = 0
            firsts = []
            best = []
            viol = []
            feasible_total = 0
            details = []
            for i, (task, item) in enumerate(data.items()):
                t, _, y, v = item
                other = list(data.values())[(i + 1) % len(data)][0]
                for seed in range(3):
                    _, q, fast, seq = rollout(model, target, item, 113 + seed, 5, adapted)
                    s = q[0][0]
                    changes += int(model.scores(s, t, fast).argmax() != model.scores(s, other, fast).argmax())
                    good = [j + 1 for j, k in enumerate(seq) if np.isfinite(y[k])]
                    feasible_total += len(good)
                    firsts.append(good[0] if good else None)
                    m = float(min(v[seq])); viol.append(m)
                    b = float(np.nanmin(y[seq])) if good else None
                    best.append(b)
                    details.append(dict(task=task, seed=seed, first_feasible=good[0] if good else None,
                                        feasible=len(good), min_violation=m, best_kg=b))
            times = [i for i in firsts if i is not None]
            bests = [b for b in best if b is not None]
            stats['adapted' if adapted else 'frozen'] = dict(
                episodes=len(firsts), found_feasible=len(times),
                feasible_rate=feasible_total / (len(firsts) * 64),
                mean_first_feasible_if_found=float(np.mean(times)) if times else None,
                median_first_feasible_if_found=float(np.median(times)) if times else None,
                mean_min_violation=float(np.mean(viol)),
                mean_best_kg_if_found=float(np.mean(bests)) if bests else None,
                first_query_condition_swap_changes=changes,
                details=details)
        out[key] = stats
    return out


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('tc', type=Path); p.add_argument('fsaf', type=Path)
    p.add_argument('--json', type=Path)
    a = p.parse_args()
    r = report(a.tc, a.fsaf)
    txt = json.dumps(r, indent=2, allow_nan=False)
    if a.json: a.json.write_text(txt + '\n')
    print(txt[:8000])