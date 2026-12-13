# -*- coding: utf-8 -*-
"""网格敏感性探针：注入 VLM 涡格密度与每段控制点数后跑一次评价。"""
import os, sys, io, json
import argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import g2_evaluator as G

ap = argparse.ArgumentParser()
ap.add_argument('--nspan', type=int, default=30)
ap.add_argument('--nchord', type=int, default=15)
ap.add_argument('--npoints', type=int, default=0)
ap.add_argument('--task', default='D01')
ap.add_argument('--out', default=None)
a = ap.parse_args()
os.chdir(G.WORK)

_orig_build_env = G.build_env
def build_env(x, af_paths, do_geometry=True):
    ns, an = _orig_build_env(x, af_paths, do_geometry)
    ad = an['cruise'].aerodynamics
    ad.settings.number_of_spanwise_vortices = a.nspan
    ad.settings.number_of_chordwise_vortices = a.nchord
    return ns, an
G.build_env = build_env

if a.npoints > 0:
    _orig_mk = G.mk_seg
    def mk_seg(Seg, tag, kind, **kw):
        sg = _orig_mk(Seg, tag, kind, **kw)
        sg.state.numerics.number_of_control_points = a.npoints
        return sg
    G.mk_seg = mk_seg

r = G.evaluate_aircraft(G.X0, G.TASK_MATRIX[a.task], use_cache=False, verbose=True)
full = json.dumps(r, ensure_ascii=False, indent=1, default=str)
if a.out:
    io.open(os.path.abspath(a.out), 'w', encoding='utf-8').write(full)
else:
    print(full[:4000])