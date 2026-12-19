# -*- coding: utf-8 -*-
import json, glob, os, hashlib, math, statistics
from collections import Counter
root=r'D:/RCAIDE/research/fsaf_aircraft_metaopt/transport/'
import sys; sys.path.insert(0,root.rstrip('/'))
from collect import metadata
meta=metadata()
def scan(folder):
    fs=glob.glob(root+'runs/%s/*/summary.json'%folder); recs=[]; errs=[]; seen=set()
    for f in fs:
        d=json.load(open(f,encoding='utf-8')); r=d['record']; k=os.path.basename(os.path.dirname(f))
        if d['metadata']!=meta: errs.append(k+':metadata')
        if r['request_id'] in seen: errs.append(k+':dup'); seen.add(r['request_id'])
        if r['outcome']!='SOLVED': errs.append(k+':outcome')
        recs.append(dict(task=d['task_id'],design=d['design_id'],feasible=r['feasible'],throttle=round(r['history'][-1]['throttle_max'],4),codes=r['failure_codes'],missions=r['n_mission_calls'],vlm=r['vlm_calls'],wall_s=r['wall_s'],request_id=r['request_id']))
    return recs,errs
out={}
for folder in ['p5_16task_gap','p5_16task_s414','p5_16task_s414_r2']:
    recs,errs=scan(folder); out[folder]=dict(n=len(recs),errors=errs,feasible=sum(r['feasible'] for r in recs),missions=sum(r['missions'] for r in recs),vlm=sum(r['vlm'] for r in recs),wall_s=round(sum(r['wall_s'] for r in recs),1),min_throttle=round(min(r['throttle'] for r in recs),4),min_at=min(recs,key=lambda r:r['throttle'])['design'],codes=dict(Counter(c.split(':')[0] for r in recs for c in r['codes'])))
    print(folder,out[folder]['n'],out[folder]['feasible'],'errors',len(errs),out[folder]['min_throttle'],out[folder]['min_at'])
# cumulative
out['cumulative_after_all']=dict(S4_11=dict(feasible=10,tested=83),S4_14=dict(feasible=0,tested=147,min_throttle=1.0542,min_design='M018'),note='S4_11 hit 10/83 after gap50 K027; S4_14 0/147 after L and M rounds')
out['S4_14_top10']=sorted([ (r['throttle'],r['design']) for f in ['p5_16task','p5_16task_gap','p5_16task_s414','p5_16task_s414_r2'] for r in scan(f)[0] if r['task']=='S4_14'], key=lambda x:x[0])[:10]
json.dump(out,open(root+'validation/p5_16task_rounds_summary.json','w'),indent=1,ensure_ascii=False)
print(json.dumps(out['S4_14_top10'])[:500])