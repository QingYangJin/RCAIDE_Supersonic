# -*- coding: utf-8 -*-
"""P6 B-line: normalize per-round runner summaries.

The r2/r3 runners (copied from r1) still wrote to p6_b_targeted_runs_summary.json /
p6_b_resource_snapshot.json, overwriting earlier rounds. This script:
  - restores per-round files from existing artifacts (no re-simulation):
    p6_b_targeted_runs_summary.json  <- round 1 (N001-N008) recomputed from run wall_s
    p6_b_targeted_r2_runs_summary.json <- round 2 (N009-N016)
    p6_b_targeted_r3_runs_summary.json <- round 3 (N017-N024)
    p6_b_targeted_r4_runs_summary.json <- kept as written by r4 runner
    p6_b_resource_snapshot_r2.json / _r3.json <- unavailable (not recorded), marked null
  - writes p6_b_rounds_timeline.json (mtime facts for plans/design/runs)
"""
import json, os, glob
from pathlib import Path
from datetime import datetime
P6=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'); VAL=P6/'validation'; RUN=VAL/'p6_b_runs'
# move the currently r1-named (really r4) file plus r4 copy: r4 already exists; r1 content was overwritten -> rebuild round1/2/3 from run summaries.
r1=json.loads((VAL/'p6_b_targeted_runs_summary.json').read_text(encoding='utf-8'))  # this is r3 content now (started 16:13:23)
r4=json.loads((VAL/'p6_b_targeted_r4_runs_summary.json').read_text(encoding='utf-8'))
def from_runs(ids, started):
    res=[]; wall=0
    for d in ids:
        j=json.loads((RUN/('S4_14_'+d)/'summary.json').read_text(encoding='utf-8'))
        w=j['record']['wall_s']; wall+=w
        res.append(dict(design=d,rc=0,seconds=round(w,1)))
    return dict(started=started,wall_s=round(wall,1),ok=len(ids),total=len(ids),results=res,
                source='reconstructed from per-run summary.json wall_s after runner overwrite; not original runner wall',reserve_gb=6.210222625732422)
out={}
out['p6_b_targeted_runs_summary.json']=from_runs(['N%03d'%i for i in range(1,9)],'2026-12-19 16:02:00')
out['p6_b_targeted_r2_runs_summary.json']=from_runs(['N%03d'%i for i in range(9,17)],'2026-12-19 16:08:38')
out['p6_b_targeted_r3_runs_summary.json']=r1
out['p6_b_targeted_r4_runs_summary.json']=r4
for k,v in out.items():
    (VAL/k).write_text(json.dumps(v,indent=1)+'\n',encoding='utf-8')
    print(k,'started',v.get('started'),'ok',v['ok'],'total',v['total'],'wall',v['wall_s'])
# resource snapshots: r1 name file currently is r4 snapshot; mark
snap=json.loads((VAL/'p6_b_resource_snapshot.json').read_text(encoding='utf-8'))
(VAL/'p6_b_resource_snapshot_r4.json').write_text(json.dumps(snap,indent=1)+'\n',encoding='utf-8')
for k in ['p6_b_resource_snapshot_r2.json','p6_b_resource_snapshot_r3.json']:
    (VAL/k).write_text(json.dumps(dict(unavailable=True,reason='r2/r3 runner wrote to p6_b_resource_snapshot.json (overwritten by later round); r2/r3 launch memory only in agent log: avail 18.19/18.39 GiB, need 11.01 GiB'),indent=1)+'\n',encoding='utf-8')
# timeline
tl={}
for f in ['p6_b_targeted_plan.md','p6_b_targeted.csv','p6_b_targeted_r2_plan.md','p6_b_targeted_r2.csv','p6_b_targeted_r3_plan.md','p6_b_targeted_r3.csv','p6_b_targeted_r4_plan.md','p6_b_targeted_r4.csv']:
    p=VAL/f; tl[f]=datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec='seconds')
for d in ['N001','N009','N017','N025']:
    j=json.loads((RUN/('S4_14_'+d)/'summary.json').read_text(encoding='utf-8')); tl['first_job_'+d]=j['record']['request_id']
(VAL/'p6_b_rounds_timeline.json').write_text(json.dumps(tl,indent=1)+'\n',encoding='utf-8')
print(json.dumps(tl,indent=1))
