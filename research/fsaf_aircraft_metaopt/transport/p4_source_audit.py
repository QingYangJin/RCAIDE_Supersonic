# -*- coding: utf-8 -*-
"""Post-collection audit for batch-1 source (8 tasks x 96 fit designs) using p4_probe.audit rules."""
import json, sys, os, collections
sys.path.insert(0, r'D:/RCAIDE/research/fsaf_aircraft_metaopt/transport'); os.chdir(r'D:/RCAIDE/research/fsaf_aircraft_metaopt/transport')
import numpy as np
from pathlib import Path
from p4_probe import plan, audit
from meta import load_sources
import argparse
p=argparse.ArgumentParser(); p.add_argument('--folder',type=Path,default=Path('runs/source')); a=p.parse_args()
jobs=plan(96)
rep=audit(a.folder,jobs)
rep['pairs']=[dict(source_a=x['source_a'],source_b=x['source_b'],common_feasible=x['common_feasible'],rho=x['rho'],top10_overlap=x['top10_overlap']) for x in rep['pairs']]
data,digest=load_sources(a.folder,1)
print('records',rep['records'],'planned',rep['planned'],'missing',len(rep['missing']),'invalid',sum(g['invalid'] for g in rep['tasks'].values()))
print('feasible_total',sum(g['feasible'] for g in rep['tasks'].values()),'infeasible_total',sum(g['infeasible'] for g in rep['tasks'].values()))
print('by task feasible', {k:g['feasible'] for k,g in rep['tasks'].items()})
print('reference', {k:g['reference'] for k,g in rep['tasks'].items()})
print('pairs common_feasible min/max', min(x['common_feasible'] for x in rep['pairs']), max(x['common_feasible'] for x in rep['pairs']), 'with rho', sum(1 for x in rep['pairs'] if x['rho'] is not None))
print('source digest', digest)
out=Path('validation')/'p4_source_b1_audit.json'
json.dump(dict(records=rep['records'],planned=rep['planned'],missing=rep['missing'],counts=rep['counts'],reasons=rep['reasons'],tasks={k:{kk:vv for kk,vv in g.items() if kk!='fit'} for k,g in rep['tasks'].items()},feasible_by_task={k:g['feasible'] for k,g in rep['tasks'].items()},infeasible_by_task={k:g['infeasible'] for k,g in rep['tasks'].items()},pairs=rep['pairs'],source_digest=digest), open(out,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
print('wrote', out)
