"""One billable design request, with an explicit ledger for all internal Missions."""
import json,math,time,os,hashlib,uuid,traceback
from sizing import MODEL,close_mass,reserve,seed_fuel,validate
from backend import solve


def _ledger_path(g):
    return str(g.LEDGER) + '.transport.jsonl'


def _record(g, row):
    """Append-only per-PID sharded request ledger. Never overwrites old data."""
    try:
        base = getattr(g, 'LEDGER', None)
        if not isinstance(base, str):
            return
        path = _ledger_path(g)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = json.dumps(row, ensure_ascii=False, default=str) + '\n'
        with open(path, 'a', encoding='utf-8') as f:
            f.write(line)
    except Exception:
        pass


def evaluate(g,t,x,limit=7):
    then=time.perf_counter()
    rid='%s-%d-%s' % (time.strftime('%Y%m%dT%H%M%S'), os.getpid(), uuid.uuid4().hex[:8])
    history=[]
    codes=[]
    r=dict(request_id=rid,task=t,x=x,model_version=MODEL,outcome='ERROR',feasible=False,
           objective_fuel_kg=None,cache_hit=False,billable=True,history=history,
           failure_codes=codes,termination='',error_type='')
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
            rec.update(fuel_target_kg=fuel,reserve_kg=reserve(burn),reserve_margin_kg=residual,
                       tank_margin_kg=rec['capacity_kg']-fuel,
                       throttle_margin=1.-rec['throttle_max'],
                       stall_margin=rec['stall_ratio']-g.FROZEN['stall_margin'])
            if not burn>0 or not rec['tank_ok'] or rec['vlm_calls']!=30:
                codes.append('INVALID_ITERATION:burn=%.4f tank_ok=%s vlm=%d' % (burn, rec['tank_ok'], rec['vlm_calls']))
                r.update(termination='INVALID_ITERATION',error_type='ValueError')
                break
            json.dumps(rec,allow_nan=False)
            if 0<=residual<=max(5.,burn*.001):
                for key in ('tank_margin_kg','throttle_margin','stall_margin',
                            'min_thrust_N','throttle_min'):
                    if rec[key]<0:
                        codes.append(key)
                # v0.2: independent structural limits (wing-area based, not the design mass)
                lim=rec.get('structural_limits') or {}
                if lim:
                    mtow_margin=lim['mtow_kg']-d['mass_kg']
                    mzfw_margin=lim['mzfw_kg']-(d['oew_kg']+t['payload_kg'])
                    rec.update(mtow_limit_kg=lim['mtow_kg'],mzfw_limit_kg=lim['mzfw_kg'],
                               mtow_margin_kg=mtow_margin,mzfw_margin_kg=mzfw_margin,
                               oew_kg=d['oew_kg'],zfw_kg=d['oew_kg']+t['payload_kg'])
                    if mtow_margin<0:
                        codes.append('MTOW_EXCEEDED:%.1f>%.1f' % (d['mass_kg'],lim['mtow_kg']))
                    if mzfw_margin<0:
                        codes.append('MZFW_EXCEEDED:%.1f>%.1f' % (d['oew_kg']+t['payload_kg'],lim['mzfw_kg']))
                if rec['stall_error']:
                    codes.append(rec['stall_error'])
                r.update(outcome='SOLVED',feasible=not codes,
                         objective_fuel_kg=None if codes else burn,
                         termination='CONVERGED')
                break
            # Secant on actual burn; target 2 kg positive reserve slack.
            slope=1. if prev is None or fuel==prev[0] else (residual-prev[1])/(fuel-prev[0])
            prev=(fuel,residual)
            fuel+=(2.-residual)/(slope if .05<slope<2 else 1.)
        else:
            codes.append('FUEL_CLOSURE_LIMIT')
            r['termination']='FUEL_CLOSURE_LIMIT'
    except Exception as exc:
        codes.append(type(exc).__name__+': '+str(exc))
        r['error_type']=type(exc).__name__
        r['termination']='EXCEPTION'
        r['traceback']=traceback.format_exc()
    r.update(n_mission_calls=sum(h['mission_calls'] for h in history),
             vlm_calls=sum(h['vlm_calls'] for h in history),wall_s=time.perf_counter()-then)
    _record(g, r)
    return r