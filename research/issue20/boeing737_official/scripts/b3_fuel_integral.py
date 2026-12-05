# -*- coding: utf-8 -*-
"""B3-0：先排查提取口径 —— fuel_consumption/cum_fuel/mass_rate 三个量到底各是什么。
用 mass_rate(kg/s) 时间积分 vs 逐段质量差，做真正的燃油独立积分。"""
import json, os
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))

def rep():
    d = json.load(open(os.path.join(HERE,'..','boeing737_check','out','baseline_segments.json'), encoding='utf-8'))
    out=[]
    for s in d['segments']:
        out.append(dict(tag=s['tag'], t=np.array(s['t'],float), mass=np.array(s['mass'],float),
                        fc=np.array(s['fuel_consumption'],float).ravel(),
                        cum=np.array(s['cum_fuel'],float).ravel(),
                        mr=np.array(s['mass_rate'],float).ravel() if s.get('mass_rate') is not None else None))
    return out

def offi():
    d = json.load(open(os.path.join(HERE,'official_segments.json'), encoding='utf-8'))
    out=[]
    for s in d['segments']:
        out.append(dict(tag=s['tag'], t=np.array(s['time'],float), mass=np.array(s['mass'],float),
                        fc=np.array(s['fuel_consumption'],float).ravel(),
                        cum=np.array(s['cum_fuel'],float).ravel(),
                        mr=np.array(s['mass_rate'],float).ravel() if s.get('mass_rate') is not None else None))
    return out

def check(segs, name):
    print('='*78); print(name)
    print(f"{'tag':22s} {'dmass':>10s} {'int_mr':>10s} {'relerr':>9s} {'fc_is_cum':>10s} {'mr_mean':>9s}")
    tot_dm=tot_I=0.0
    rows=[]
    for s in segs:
        dm = float(s['mass'][0]-s['mass'][-1])
        mr = s['mr']; t = s['t']
        I = float(np.trapezoid(mr, t)) if (mr is not None and len(mr)==len(t)) else float('nan')
        fc_is_cum = bool(np.allclose(s['fc'], s['cum'])) if len(s['fc'])==len(s['cum']) else False
        rel = (I-dm)/dm if dm else float('nan')
        tot_dm += dm; tot_I += I
        rows.append(dict(tag=s['tag'], dmass=dm, integral_mass_rate=I, rel=rel, fc_equals_cum=fc_is_cum))
        print(f"{s['tag']:22s} {dm:10.3f} {I:10.3f} {rel:9.2e} {str(fc_is_cum):>10s} {np.mean(mr) if mr is not None else float('nan'):9.4f}")
    print(f"{'TOTAL':22s} {tot_dm:10.3f} {tot_I:10.3f} {(tot_I-tot_dm)/tot_dm:9.2e}")
    return rows, tot_dm, tot_I

r=rep(); o=offi()
rr, rdm, rI = check(r,'repo (local RCAIDE 1.5.0)')
oo, odm, oI = check(o,'official (env_off wheel 1.5.0)')
json.dump(dict(repo=dict(rows=rr,total_dmass=rdm,total_integral=rI),
               official=dict(rows=oo,total_dmass=odm,total_integral=oI)),
          open(os.path.join(HERE,'b3_fuel_integral.json'),'w'), indent=1, ensure_ascii=False)
