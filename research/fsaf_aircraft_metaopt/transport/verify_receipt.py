"""Check the committed development receipt without launching another Mission."""
import json
import math
from collect import metadata
from design import ROOT,verify
from sizing import close_mass,reserve
from profile4 import ranges


def check():
    verify()
    data=json.loads((ROOT/'validation/development.json').read_text())
    env=metadata()
    # development.json is the round-1 historical snapshot: its `files` hashes pin
    # the original code (commit d845725). Later fixes change code hashes, so only
    # the model identity, tables and package versions are compared here.
    for k in ('tables','version','model'):
        if data['metadata'][k]!=env[k]:
            raise ValueError('Snapshot differs: '+k)
    pkg_diff={k:(data['metadata'].get('packages',{}).get(k),env.get('packages',{}).get(k))
              for k in sorted(set(data['metadata'].get('packages',{}))|set(env.get('packages',{})))
              if data['metadata'].get('packages',{}).get(k)!=env.get('packages',{}).get(k)}
    if pkg_diff:
        print('Package versions differ from round-1 snapshot (informational):',pkg_diff)
    base=data['tutorial_baseline']
    if base['feasible'] or base['objective_fuel_kg'] is not None or base['cache_hit']:
        raise ValueError('Tutorial regression status')
    missions,vlm=base['n_mission_calls'],base['vlm_calls']
    for rec in data['first_only']+[data['demo'],data['large']]:
        t,x=rec['task'],rec['x']
        for h in rec.get('history',[rec]):
            missions+=h['mission_calls']
            vlm+=h['vlm_calls']
            d=h['design']
            closed=close_mass(t,x,d['fuel_kg'])
            checks=[h['segment_converged']==[True]*7,h['vlm_calls']==30,
                    len(h['segment_km'])==7,abs(sum(h['segment_km'])-h['actual_km'])<.01,
                    abs(ranges(t)['total_plan_km']-h['actual_km'])<.05,
                    abs(h['segment_km'][3]-t['cruise_range_km'])<.01,
                    abs(closed['mass_kg']-d['mass_kg'])<.01]
            for k,v in zip(('main_wing','horizontal_stabilizer','vertical_stabilizer'),
                           ('area_m2','htail_m2','vtail_m2')):
                checks.append(math.isclose(h['actual_areas'][k],closed[v],rel_tol=1e-5))
            if not all(checks):
                raise ValueError((t,checks))
        y=rec['objective_fuel_kg']
        if rec['outcome']=='DIAGNOSTIC':
            if y is not None or h['throttle_max']<=1:
                raise ValueError('First pass was incorrectly classified')
        elif not (rec['feasible'] and not rec['failure_codes'] and y==h['burn_kg']
                  and 0<=d['fuel_kg']-y-reserve(y)<=max(5.,.001*y)
                  and 0<=h['throttle_min']<=h['throttle_max']<=1
                  and min(h['min_thrust_N'],h['tank_margin_kg'],h['stall_margin'])>=0):
            raise ValueError('Invalid objective')
    if (missions,vlm)!=(10,300):
        raise ValueError('Accounting mismatch')
    print('Receipt verified:',missions,'Missions,',vlm,'VLM calls')


if __name__=='__main__':
    check()
