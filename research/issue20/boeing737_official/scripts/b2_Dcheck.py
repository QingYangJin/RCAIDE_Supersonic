# -*- coding: utf-8 -*-
"""用 RCAIDE 自己的谱微分矩阵 D 复核 Landing 加速度自洽性（np.gradient 在 Chebyshev 网格上会严重低估高频震荡）。"""
import os, json, pickle
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
r = pickle.load(open(os.path.join(HERE, 'official_results.pkl'), 'rb'))
segs = list(r.segments)
rows = []
for seg in segs:
    try:
        D = np.asarray(seg.state.numerics.time.differentiate, float)
        v = np.asarray(seg.conditions['frames']['inertial']['velocity_vector'], float)
        ax = np.asarray(seg.conditions['frames']['inertial']['acceleration_vector'], float)
    except Exception as e:
        rows.append({'tag': str(seg.tag), 'err': str(e)}); continue
    dv = D @ v
    rel = np.abs(dv - ax) / np.maximum(np.abs(ax), 1e-6)
    rows.append({'tag': str(seg.tag), 'n': int(D.shape[0]),
                 'max_abs_err': float(np.max(np.abs(dv - ax))),
                 'max_rel_err': float(np.max(rel)),
                 'D_row0_sum': float(D[0].sum()), 'D_rowlast_sum': float(D[-1].sum())})
json.dump(rows, open(os.path.join(HERE, 'b2_Dcheck.json'), 'w'), indent=1)
print('%-10s %4s %12s %12s' % ('tag','n','max_abs_err','max_rel_err'))
for x in rows:
    if 'err' in x: print(x['tag'], 'ERR', x['err']); continue
    print('%-10s %4d %12.3e %12.3e' % (x['tag'], x['n'], x['max_abs_err'], x['max_rel_err']))
