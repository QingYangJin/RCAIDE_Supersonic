"""Audit separate calibration probes without adding them to the training pool."""
import json,hashlib,math
from pathlib import Path
from design import read,values,X,T
from p5_probe import proposals


def audit(folder):
    tasks={r['task_id']:values(r,T) for r in read('tasks') if r['split']=='source'}
    wings={r['design_id']:values(r,X) for r in [*proposals(),*read('wings')] if r.get('use')!='holdout'}
    rows=[]
    ids=set()
    for path in sorted(folder.glob('*/summary.json')):
        data=json.loads(path.read_text())
        t,k=data['task_id'],data['design_id']
        rec=data['record']
        if rec['task']!=tasks[t] or rec['x']!=wings[k] or rec['request_id'] in ids:
            raise ValueError(path)
        ids.add(rec['request_id'])
        row=dict(task=t,design=k,x15=rec['x']['x15'],request=rec['request_id'],
                 model=rec['model_version'],outcome=rec['outcome'],feasible=rec['feasible'],
                 fuel_kg=rec['objective_fuel_kg'],codes=rec['failure_codes'],wall_s=rec['wall_s'],
                 missions=rec['n_mission_calls'],vlm=rec['vlm_calls'])
        if row['outcome']=='SOLVED':
            pp=path.with_name('points.json')
            traces=json.loads(pp.read_text())
            peak=data['peaks'][-1]
            if (rec['termination']!='CONVERGED' or row['vlm']!=30*len(traces)
                    or row['missions']!=len(traces) or any(len(z)!=112 for z in traces)
                    or peak!=max(traces[-1],key=lambda z:z['throttle'])
                    or not math.isclose(peak['throttle'],rec['history'][-1]['throttle_max'])
                    or row['feasible']!=(row['fuel_kg'] is not None)
                    or row['feasible']==bool(row['codes'])):
                raise ValueError(path)
            row.update(peak=peak,points_sha=hashlib.sha256(pp.read_bytes()).hexdigest(),
                       fuel_residual_kg=[v['reserve_margin_kg'] for v in rec['history']])
        rows.append(row)
    return dict(scope='Engineering diagnostics only; independent of the coverage pilot',
                attempts=len(rows),missions=sum(r['missions'] for r in rows),
                vlm=sum(r['vlm'] for r in rows),records=rows)


if __name__=='__main__':
    import sys
    print(json.dumps(audit(Path(sys.argv[1])),indent=2,allow_nan=False))
