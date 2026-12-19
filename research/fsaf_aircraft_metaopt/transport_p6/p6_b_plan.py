# -*- coding: utf-8 -*-
"""P6 B-line: budget /补齐 plan for 16-task independent candidate pools (no new sim)."""
import json, statistics as st
from pathlib import Path
from collections import defaultdict
ROOT=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
P6=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'); VAL=P6/'validation'
A=json.loads((VAL/'p6_b_audit.json').read_text(encoding='utf-8'))
RR=A['records']; TASKS=[f'S4_{i:02}' for i in range(9,17)]
# round numbers include N rounds when completed (announced in report separately)
# observed per-task wall/mission/vlm from 428 audit records
per={}
for t in TASKS:
    q=[r for r in RR if r['task']==t]
    wall=sum(r['wall_s'] for r in q); mis=sum(r['mission_calls'] for r in q); vlm=sum(r['vlm_calls'] for r in q)
    per[t]=dict(n=len(q),feasible=sum(1 for r in q if r['feasible']),wall_s=wall,mis=mis,vlm=vlm,
                wall_per_job_s=round(wall/len(q),1),mis_per_job=round(mis/len(q),2),vlm_per_job=round(vlm/len(q),1))
# outstanding coverage toward 80 DESIGN target
# For six tasks (S4_09,10,12,13,15,16): explored 33 designs (32 C80 + D093), so missing from C80 pool = 48 each.
c80=A['pool80_coverage']['per_task']
need={}
for t in TASKS:
    have=c80[t]['observed']; miss=80-have
    need[t]=dict(have_c80=have,missing_c80=miss)
plan=dict(
 schema='p6_b_budget_plan_v1',
 goal='16-task independent candidate pools; no common-feasible gate; per task target = 80 valid (v0.3) observations',
 basis='measured 428 existing P5 v0.3 records in p6_b_audit.json (not a promise of throughput; measured on this machine while C-line training was idle/other workloads may vary)',
 per_task_observed=per,
 in_c80_pool_observed={t:c80[t]['observed'] for t in TASKS},
 in_c80_pool_feasible={t:c80[t]['feasible'] for t in TASKS},
 missing_c80_to_80={t:need[t]['missing_c80'] for t in TASKS},
 total_missing_c80_to_80=sum(need[t]['missing_c80'] for t in TASKS),
 # budget estimates: use per-task measured wall/mis values where available for same task; else mean
 budget_if_fill_c80_with_existing_pool=dict(
   jobs=sum(need[t]['missing_c80'] for t in TASKS),
   note='Fill remaining 48 C80 designs (H001,H003-H032,G001-G016,K027) for the six tasks S4_09/10/12/13/15/16. S4_11 and S4_14 already have all 80 C80 designs observed.',
   wall_s_if_4workers=round(sum(need[t]['missing_c80']*per[t]['wall_per_job_s'] for t in TASKS)/4,1),
   wall_h_if_4workers=round(sum(need[t]['missing_c80']*per[t]['wall_per_job_s'] for t in TASKS)/4/3600,2),
   wall_s_if_8workers=round(sum(need[t]['missing_c80']*per[t]['wall_per_job_s'] for t in TASKS)/8,1),
   missions=round(sum(need[t]['missing_c80']*per[t]['mis_per_job'] for t in TASKS)),
   vlm=round(sum(need[t]['missing_c80']*per[t]['vlm_per_job'] for t in TASKS)),
   memory_per_job_gb=0.95, note_memory='P5 measured 8-worker peak WS ~0.95 GB/job (p4_memory_w8.json); workers<=4 keeps need ~11 GiB <= reserve gate 6.21 + 4*1.2',
 ),
 # better: a stratified supplement (not only the biased 80 pool)
 wider_plan=dict(
   why='The C80 H/G/K pool is a biased 8-task pool (focused/global/r2 strata; not a random sample of 16-task design space). After reaching 80 via reused C80 designs, add per-task wide coverage and local boundary strata for the 6 saturated tasks (they now only have common33: 31 r2 + H002).',
   proposed=[
     dict(step='P6-B-1', what='fill the 48 missing C80 designs for S4_09,S4_10,S4_12,S4_13,S4_15,S4_16 (288 jobs) — gives all 16 tasks the complete C80 80-design pool; reuse judged same model/task/design only', jobs=288, wall_h_4w=2.8, missions=893, vlm=26817),
     dict(step='P6-B-2', what='new task-specific wide LHS + boundary samples for S4_09,S4_10,S4_12,S4_13,S4_15,S4_16 (~16 global + 16 focused each = 32×6=192 jobs); then consider S4_11 (only 10/83 feasible) and S4_14 (0/155) for targeted boundary design', jobs=192, wall_h_4w=1.9, missions=595, vlm=17855),
     dict(step='P6-B-3', what='only if feasible floor needed: S4_14 boundary search already done N=8+8; stop unless A-line model/calibration changes or a new mechanism is found. S4_11 needs local boundary fill toward >=10 + coverage (10/83 feasible now).', jobs='0 (S4_14) / 32-48 (S4_11 boundary)', wall_h_4w='~0.3-0.5'),
   ],
   extra_note='All budgets assume BLAS=1 per process and <=4 concurrent workers, and availability gate avail >= max(4 GiB, 20% total) + 1.2 GiB*workers.',
 ),
 gate=dict(reserve_rule='max(4 GiB, 20% total RAM)', total_ram_gib=31.05, reserve_gib=6.21, need_at_4workers_gib=11.01,
           measured_avail_gib_at_1602=18.43, c_line_training_processes_at_start=0,
           worker_cap=4, blas_threads_per_process=1),
)
(VAL/'p6_b_budget_plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
for t in TASKS: print(t, per[t], 'missingC80', need[t]['missing_c80'])
print('budget c80 fill', plan['budget_if_fill_c80_with_existing_pool']['jobs'],'jobs',plan['budget_if_fill_c80_with_existing_pool']['wall_h_if_4workers'],'h@4w',plan['budget_if_fill_c80_with_existing_pool']['missions'],'missions',plan['budget_if_fill_c80_with_existing_pool']['vlm'],'vlm')
