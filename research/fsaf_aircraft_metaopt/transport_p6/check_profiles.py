"""Check planning distances independently using RCAIDE kinematics (no force balance)."""
import json
from design import T,values,read,verify
from profile4 import full_legs,rcaide_ranges

if __name__=='__main__':
    verify()
    errors=[]
    totals=[]
    for r in read('tasks'):
        t=values(r,T)
        legs=list(full_legs(t))
        actual=rcaide_ranges(t)
        if len(actual)!=7 or not all(d>0 for d in actual):
            raise ValueError(r)
        for a,b in zip(legs,legs[1:]):
            if (a['h_end_m'],a['tas_end_ms'])!=(b['h_start_m'],b['tas_start_ms']):
                raise ValueError('Discontinuity')
        totals.append(sum(actual))
        errors.append(max([abs(sum(actual)-float(r['total_plan_km']))]+
                          [abs(d-leg['distance_km']) for d,leg in zip(actual,legs)]))
    if not max(errors)<.05:
        raise ValueError(max(errors))
    print(json.dumps(dict(count=len(errors),max_error_km=max(errors),
                          min_km=min(totals),max_km=max(totals))))
