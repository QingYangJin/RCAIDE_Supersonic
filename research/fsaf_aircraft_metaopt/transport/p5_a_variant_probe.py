"""P5 A-line one-at-a-time diagnostics on transport-tutorial-v0.3.

Does not edit any frozen model file. Overrides calibration constants or the
control-point count in memory only, then reuses p5_probe.run on a new output dir.
"""
import os
for key in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS'):
    os.environ[key]='1'
import argparse, json
from pathlib import Path
import p5_probe, calibration, backend


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--task', required=True)
    ap.add_argument('--design', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--tit', type=float)
    ap.add_argument('--nacelle', type=float)
    ap.add_argument('--ncp', type=int)
    a=ap.parse_args()
    tags=[]
    if a.tit is not None:
        calibration.TURBOFAN_TIT_K=a.tit; tags.append('TIT=%gK'%a.tit)
    if a.nacelle is not None:
        calibration.FAN_NACELLE_DIAMETER_M=a.nacelle; tags.append('nacelle_d=%g'%a.nacelle)
    if a.ncp:
        inner=backend.mission
        def _mission(t, analyses=None, make=None):
            mm=inner(t, analyses, make)
            for s in mm.segments:
                s.state.numerics.number_of_control_points=a.ncp
            return mm
        backend.mission=_mission; tags.append('NCP=%d'%a.ncp)
    out=Path(a.out)
    p5_probe.run(a.task, a.design, out)
    sp=out/'summary.json'
    d=json.loads(sp.read_text())
    d['variant']=dict(tags=tags, tit_K=a.tit, nacelle_diameter_m=a.nacelle, ncp=a.ncp)
    sp.write_text(json.dumps(d, indent=2, ensure_ascii=False)+'\n')
    print('VARIANT', tags)


if __name__=='__main__':
    main()
