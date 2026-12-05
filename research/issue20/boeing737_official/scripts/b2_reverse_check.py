# -*- coding: utf-8 -*-
"""从已 pickle 结果检查各网络的 reverse_thrust 标志 + Landing 段推力方向。"""
import os, pickle, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
r = pickle.load(open(os.path.join(HERE, 'official_results.pkl'), 'rb'))
segs = list(r.segments)
L = segs[-1]
out = {}
# 尝试从任一段的 analyses.vehicle.networks 读 reverse_thrust
for seg in (segs[0], segs[-1]):
    try:
        veh = seg.analyses.vehicle
        nets = veh.networks
        info = {}
        for tag in nets:
            try:
                info[tag] = {'reverse_thrust': bool(getattr(nets[tag], 'reverse_thrust', None))}
            except Exception as e:
                info[tag] = str(e)
        out[str(seg.tag)] = info
    except Exception as e:
        out[str(seg.tag)] = 'ERR ' + str(e)
print(json.dumps(out, indent=1, default=str))

c = L.conditions
thr = np.asarray(c['energy']['thrust_force_vector'], float).ravel()
print('Landing thrust_force_vector shape', np.asarray(c['energy']['thrust_force_vector']).shape)
print('thrust[0:12]', [round(x,1) for x in thr[:12]])
# 3-vector 解析
arr = np.asarray(c['energy']['thrust_force_vector'], float).reshape(-1, 3) if thr.size % 3 == 0 else None
if arr is not None:
    print('thrust x per point', [round(x,1) for x in arr[:, 0]])
    print('thrust z per point', [round(x,1) for x in arr[:, 2]])
    print('n_negative_x', int((arr[:,0] < 0).sum()), 'of', arr.shape[0])
