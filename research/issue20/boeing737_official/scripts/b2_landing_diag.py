# -*- coding: utf-8 -*-
"""B2：Landing 段病态诊断 —— 逐点残差/力/速度/油门/推力/摩擦，定位反常来源。
用官方环境 + 官方脚本，只跑 Landing 段（前面段照跑以拿到接地初值），不改物理设置。
"""
import os, sys, json, time
os.environ.setdefault('MPLBACKEND','Agg')
import numpy as np
HERE=os.path.dirname(os.path.abspath(__file__))
RUN=os.path.join(HERE,'run','VnV','Vehicles')
os.chdir(RUN); sys.path.insert(0,HERE)
sys.argv=['x']

import Boeing_737_800_official as B
import RCAIDE
from RCAIDE.Framework.Core import Units

t0=time.time()
veh=B.vehicle_setup(); cfg=B.configs_setup(veh); ana=B.analyses_setup(cfg)
mis_,ms=B.mission_setup(ana), None
mss=B.missions_setup(mis_)
res=mss.base_mission.evaluate()
print('eval done',round(time.time()-t0,1),flush=True)

seg=list(res.segments)[-1]
print('TAG',seg.tag,flush=True)
c=seg.conditions
ine=c['frames']['inertial']; fs=c['freestream']; w=c['weights']['vehicle']; en=c['energy']
f=lambda d,k: np.asarray(d[k],dtype=float).ravel() if k in d else None
v=f(ine,'velocity_vector')  # flattened, need reshape
print('velocity_vector len', None if v is None else len(v), flush=True)
vv=np.asarray(ine['velocity_vector'],dtype=float).reshape(-1,3)
print('vv shape',vv.shape,flush=True)
acc=np.asarray(ine['acceleration_vector'],dtype=float).reshape(-1,3)
print('acc shape',acc.shape,flush=True)
tv=np.asarray(ine['time'],dtype=float).ravel()
tv2=np.asarray(ine['total_force_vector'],dtype=float).reshape(-1,3)
print('force shape',tv2.shape,flush=True)
out=dict(tag=str(seg.tag),n=len(tv))
def col(name,arr,idx=0):
    if arr is None: return None
    a=np.asarray(arr,dtype=float)
    if a.ndim==1: return a.tolist()
    return a[:,idx].tolist()
out['time']=tv.tolist()
out['vx']=col('vx',vv,0); out['vz']=col('vz',vv,2)
out['ax']=col('ax',acc,0)
out['Fx']=col('Fx',tv2,0); out['Fz']=col('Fz',tv2,2)
out['mass']=np.asarray(w['mass'],dtype=float).ravel().tolist()
out['altitude']=np.asarray(fs['altitude'],dtype=float).ravel().tolist()
out['tas']=np.asarray(fs['velocity'],dtype=float).ravel().tolist()
out['friction']=np.asarray(c['ground']['friction_coefficient'],dtype=float).ravel().tolist()
try: out['ground_force']=np.asarray(ine['ground_force_vector'],dtype=float).reshape(-1,3)[:,0].tolist()
except Exception as e: out['ground_force']=None
try: out['throttle']=np.asarray(en['throttle'],dtype=float).ravel().tolist()
except Exception: out['throttle']=None
try: out['thrust']=np.asarray(en['thrust_force_vector'],dtype=float).reshape(-1,3)[:,0].tolist()
except Exception: out['thrust']=None
try: out['un_gt']=np.asarray(seg.state.unknowns['ground_velocity'],dtype=float).ravel().tolist()
except Exception: out['un_gt']=None
try: out['un_t']=float(np.asarray(seg.state.unknowns['elapsed_time'],dtype=float).ravel()[0])
except Exception: out['un_t']=None
try:
    r=seg.state.residuals
    out['res_fx']=np.asarray(r['force_x'],dtype=float).ravel().tolist()
    out['res_fve']=float(np.asarray(r['final_velocity_error'],dtype=float).ravel()[0])
except Exception as e:
    out['res_err']=str(e)
json.dump(out,open(os.path.join(HERE,'b2_landing_diag.json'),'w'),indent=1)
print('saved b2_landing_diag.json',flush=True)
for k in ['un_t','res_fve']:
    print(k,out.get(k),flush=True)
print('vx',out['vx'],flush=True)
