"""One billable design request, with an explicit ledger for all internal Missions."""
import json,math,time,traceback
from sizing import MODEL,close_mass,reserve,seed_fuel,validate
from backend import solve


def evaluate(g,t,x,limit=7):
    then=time.perf_counter()
    history=[]
    codes=[]
    r=dict(task=t,x=x,model_version=MODEL,outcome='ERROR',feasible=False,
           objective_fuel_kg=None,cache_hit=False,billable=True,history=history,
           failure_codes=codes)
    try:
        validate(t,x)
        fuel=seed_fuel(t,x)
        prev=None
        for i in range(limit):
            d=close_mass(t,x,fuel)
            rec=dict(iteration=i+1,design=d,mission_calls=0)
            history.append(rec)
            start=time.perf_counter()
            g.reset_vlm_calls()
            try:
                solve(g,t,d,rec)
            finally:
                rec.update(vlm_calls=g.vlm_call_count(),wall_s=time.perf_counter()-start)
            burn=rec['burn_kg']
            residual=fuel-burn-reserve(burn)
            rec.update(reserve_kg=reserve(burn),reserve_margin_kg=residual,
                       tank_margin_kg=rec['capacity_kg']-fuel,
                       throttle_margin=1.-rec['throttle_max'],
                       stall_margin=rec['stall_ratio']-g.FROZEN['stall_margin'])
            if not burn>0 or not rec['tank_ok'] or rec['vlm_calls']!=30:
                raise ValueError('Invalid fuel, tank or VLM count')
            json.dumps(rec,allow_nan=False)
            if 0<=residual<=max(5.,burn*.001):
                for key in ('tank_margin_kg','throttle_margin','stall_margin',
                            'min_thrust_N','throttle_min'):
                    if rec[key]<0:
                        codes.append(key)
                if rec['stall_error']:
                    codes.append(rec['stall_error'])
                r.update(outcome='SOLVED',feasible=not codes,
                         objective_fuel_kg=None if codes else burn)
                break
            # Secant on actual burn; target 2 kg positive reserve slack.
            slope=1. if prev is None or fuel==prev[0] else (residual-prev[1])/(fuel-prev[0])
            prev=(fuel,residual)
            fuel+=(2.-residual)/(slope if .05<slope<2 else 1.)
        else:
            codes.append('FUEL_CLOSURE_LIMIT')
    except Exception as exc:
        codes.append(type(exc).__name__+': '+str(exc))
        r['traceback']=traceback.format_exc()
    r.update(n_mission_calls=sum(h['mission_calls'] for h in history),
             vlm_calls=sum(h['vlm_calls'] for h in history),wall_s=time.perf_counter()-then)
    return r
