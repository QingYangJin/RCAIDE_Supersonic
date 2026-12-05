# -*- coding: utf-8 -*-
"""Landing 段力平衡分解：推力 vs 摩擦 vs 气动阻力，验证「正推力与摩擦在 ~78 m/s 平衡」假设。"""
import os, pickle, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
r = pickle.load(open(os.path.join(HERE, 'official_results.pkl'), 'rb'))
segs = list(r.segments)
L = segs[-1]
c = L.conditions

def get(d, k):
    try:
        return np.asarray(d[k], float).ravel()
    except Exception:
        return None

gf = np.asarray(c['frames']['inertial']['ground_force_vector'], float).reshape(-1, 3)
tf = np.asarray(c['energy']['thrust_force_vector'], float).reshape(-1, 3)
ff = np.asarray(c['frames']['inertial']['total_force_vector'], float).reshape(-1, 3)
m = np.asarray(c['weights']['vehicle']['mass'], float).ravel()
ax = np.asarray(c['frames']['inertial']['acceleration_vector'], float).reshape(-1, 3)[:, 0]
vx = np.asarray(c['frames']['inertial']['velocity_vector'], float).reshape(-1, 3)[:, 0]
fr = np.asarray(c['ground']['friction_coefficient'], float).ravel()
W = m * 9.80665
N = gf[:, 2]
Ffriction_expected = N * fr[0]
print('idx  vx      thrust_x   ground_x   Ffric_exp  total_Fx   m*ax      N(=ground_z)  W')
for i in range(len(vx)):
    print('%2d %8.2f %10.0f %10.0f %10.0f %10.0f %10.0f %12.0f %8.0f' % (
        i, vx[i], tf[i,0], gf[i,0], Ffriction_expected[i], ff[i,0], m[i]*ax[i], N[i], W[i]))
print()
print('N/W ratio', [round(float(x),3) for x in (N/W)])
print('friction*N (kN)', [round(float(x/1000),1) for x in Ffriction_expected])
print('thrust_x (kN)', [round(float(x/1000),1) for x in tf[:,0]])
print('lift = W - N (kN)', [round(float(x/1000),1) for x in (W-N)])
print()
print('balance: thrust_x + ground_x (should = total_Fx - aero? check)')
resid = ff[:,0] - (tf[:,0] + gf[:,0])
print('total_Fx - (thrust_x+ground_x) =', [round(float(x),1) for x in resid], '  (= 气动阻力 x)')
