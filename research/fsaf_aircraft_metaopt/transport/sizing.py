"""Development sizing for a continuous twinjet. SI, except mission range in km."""
import math
import numpy as np
from scipy.optimize import brentq
from design import T,X,XB,X0,ENVELOPE,scale
from profile4 import ranges,airspeed

MODEL='transport-tutorial-v0.1'
G=9.80665
ANCHORS=[dict(zip(T,v)) for v in [(.755,550.,17000.,10668.),
                                    (.78,3200.,34000.,10500.),
                                    (.82,6500.,55000.,11000.)]]


def decode(u):
    u=np.asarray(u,float)
    if u.shape!=(len(X),) or not np.all((u>=0)&(u<=1)):
        raise ValueError('Expected 17 unit coordinates')
    return dict(zip(X,scale(u,XB)))


def validate(t,x):
    for values,keys,bounds in [(t,T,ENVELOPE),(x,X,XB)]:
        if set(values)!=set(keys) or not all(lo<=values[k]<=hi for k,(lo,hi) in zip(keys,bounds)):
            raise ValueError('Out of domain or unexpected keys')


def shape(mass,t,x):
    area=mass/x['x1']
    span=math.sqrt(area*x['x2'])
    widths=np.diff([0.,x['x8'],.963,1.])
    c=np.cumprod([1.,x['x3'],x['x4'],x['x5']])
    c*=area/(span*np.dot(widths,(c[:-1]+c[1:])/2))
    mac=span/area*np.dot(widths,(c[:-1]**2+c[1:]**2+c[:-1]*c[1:])/3)
    wing={**{k:x[k] for k in X[5:14]},**dict(zip(X[:5],[*c,span]))}
    # Provisional cabin volume rule. Usable fraction, payload density and
    # infrastructure allowance are research priors, not type certification.
    volume=70.+t['payload_kg']/100.
    diameter=(4*volume/(math.pi*.56*x['x16']))**(1/3)
    length=diameter*x['x16']
    sh=x['x17']*area*mac/(.46*length)
    sv=.083*area*span/(.41*length)
    thrust=G*mass*x['x15']
    return dict(mass_kg=mass,area_m2=area,span_m=span,mac_m=mac,wing=wing,
                fuselage_m=length,diameter_m=diameter,usable_m3=volume,
                htail_m2=sh,vtail_m2=sv,static_N=thrust,engine_N=thrust/2)


def components(d,x):
    # kg. Uncalibrated power laws normalized near the 737 reference point.
    w=d['mass_kg']/73413.
    a=d['area_m2']/127.56
    tc=.55*x['x13']+.45*x['x14']
    sweep=math.cos(math.radians(25))/math.cos(math.radians(x['x7']))
    return dict(wing=8300*w**.45*a**.55*(x['x2']/9.23)**.55*sweep/tc**.4,
                shell=9300*(d['diameter_m']*d['fuselage_m']/(3.76*38.02))**1.12,
                tails=1900*((d['htail_m2']+d['vtail_m2'])/55.)**.95,
                propulsion=6400*(d['static_N']/245000)**.88,
                gear=3100*w**.85,systems=7600*w**.65,
                interior=4813*(d['usable_m3']/240.)**.90)


def close_mass(t,x,fuel):
    validate(t,x)
    if not math.isfinite(fuel) or fuel<=0:
        raise ValueError('Invalid fuel')
    def residual(m):
        return m-t['payload_kg']-fuel-sum(components(shape(m,t,x),x).values())
    m=brentq(residual,t['payload_kg']+fuel,650000.)
    d=shape(m,t,x)
    parts=components(d,x)
    d.update(oew_kg=sum(parts.values()),parts_kg=parts,fuel_kg=fuel,
             mass_residual_kg=residual(m))
    return d


def reserve(burn):
    return max(1500.,.05*burn)


def seed_fuel(t,x):
    v=airspeed(t['cruise_alt_m'],t['cruise_mach'])
    frac=1-math.exp(-.61*ranges(t)['total_plan_km']/(3.6*v*16.)-.013)
    def error(f):
        burn=frac*close_mass(t,x,f)['mass_kg']
        return f-burn-reserve(burn)
    f=2500.
    while error(f)<0:
        f*=1.5
    return brentq(error,1.,f)
