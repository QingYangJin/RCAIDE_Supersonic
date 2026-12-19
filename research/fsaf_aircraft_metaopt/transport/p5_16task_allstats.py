# -*- coding: utf-8 -*-
import json, csv, os, glob, statistics
from collections import Counter
root=r'D:/RCAIDE/research/fsaf_aircraft_metaopt/transport/'
# gather all S4_11/S4_14 summaries from 3 rounds
def load(folders, test_tasks):
    out={}
    for folder in folders:
        for f in glob.glob(root+'runs/%s/*/summary.json'%folder):
            d=json.load(open(f,encoding='utf-8')); r=d['record']; t=d.get('task_id'); des=d.get('design_id')
            if t in test_tasks and des: out[(t,des)]=(folder, r['feasible'], r['history'][-1]['throttle_max'], r['failure_codes'], r['n_mission_calls'], r['vlm_calls'], r['wall_s'])
    return out
a=load(['p5_16task'], ['S4_11','S4_14'])
b=load(['p5_16task_gap'], ['S4_11','S4_14'])
c=load(['p5_16task_s414'], ['S4_14'])
e=load(['p5_16task_s414_r2'], ['S4_14'])
print(len(a),len(b),len(c),len(e))
for t in ['S4_11','S4_14']:
    allr={**{k:v for k,v in a.items() if k[0]==t}, **{k:v for k,v in b.items() if k[0]==t}, **{k:v for k,v in c.items() if k[0]==t}, **{k:v for k,v in e.items() if k[0]==t}}
    ff=[k[1] for k,v in allr.items() if v[1]]
    print(t,'total designs tested',len(allr),'feasible',len(ff),'min thr',round(min(v[2] for v in allr.values()),4),'at',min(allr,key=lambda k:allr[k][2])[1])
print('all S4_14 total mission/vlm/wall', sum(v[4] for k,v in {**a,**b,**c,**e}.items() if k[0]=='S4_14'), sum(v[5] for k,v in {**a,**b,**c,**e}.items() if k[0]=='S4_14'))
# top 10 S4_14 designs
all14={**{k:v for k,v in a.items() if k[0]=='S4_14'}, **{k:v for k,v in b.items() if k[0]=='S4_14'}, **c, **e}
for k in sorted(all14,key=lambda k:all14[k][2])[:10]: print(k[1],round(all14[k][2],4),all14[k][0])