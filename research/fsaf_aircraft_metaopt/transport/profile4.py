"""Seven-segment still-air planning profiles. SI units except ranges (km)."""
import math
import numpy as np

def airspeed(h,m):
    z=h*6371000./(6371000.+h)
    return m*math.sqrt(1.4*287.0528742*max(216.65,288.15-.0065*z))


def legs(t):
    h,m,r=[float(t[k]) for k in ('cruise_alt_m','cruise_mach','cruise_range_km')]
    v=airspeed(h,m)
    # Preserve the legacy knots for normal jet conditions, avoid zero-duration legs.
    h1,h2,hd,hf=3000.,min(8000.,.8*h),4000.,1500.
    v0,vf=125.,145.
    vc=min(190.,v0+.85*(v-v0))
    vd=min(200.,vf+.85*(v-vf))
    ve=min(170.,vf+.45*(v-vf))
    cr,dr=(10.,7.,6.),(6.,6.,4.)
    if not (h>h2>max(h1,hd) and hd>hf and v>max(v0,vf) and r>0):
        raise ValueError('Invalid reference profile')
    return [('climb_1',0.,h1,v0,v0,cr[0]),('climb_2',h1,h2,v0,vc,cr[1]),
            ('climb_3',h2,h,vc,v,cr[2]),('cruise',h,h,v,v,0.),
            ('descent_1',h,h2,v,vd,dr[0]),('descent_2',h2,hd,vd,ve,dr[1]),
            ('descent_3',hd,hf,ve,vf,dr[2])]


def full_legs(t):
    for tag,h0,h1,v0,v1,rate in legs(t):
        if tag=='cruise':
            dt=1000.*float(t['cruise_range_km'])/v0
            km=float(t['cruise_range_km'])
        else:
            dt=abs(h1-h0)/rate
            def integral(v):
                return .5*(v*math.sqrt(v*v-rate*rate)-rate**2*math.acosh(v/rate))
            mean=(integral(v1)-integral(v0))/(v1-v0) if v1!=v0 else math.sqrt(v0*v0-rate*rate)
            km=dt*mean/1000.
        yield dict(segment=tag,h_start_m=h0,h_end_m=h1,tas_start_ms=v0,tas_end_ms=v1,
                   rate_abs_ms=rate,duration_s=dt,distance_km=km)


def ranges(t):
    d=[l['distance_km'] for l in full_legs(t)]
    return dict(climb_km=round(sum(d[:3]),6),descent_km=round(sum(d[4:]),6),
                total_plan_km=round(sum(d),6))


def specs(t):
    for tag,h0,h1,v0,v1,rate in legs(t):
        if tag=='cruise':
            yield tag,'Cruise.Constant_Mach_Constant_Altitude',dict(
                altitude=h0,mach_number=t['cruise_mach'],distance=1000*t['cruise_range_km'])
        elif tag=='climb_1':
            yield tag,'Climb.Constant_Speed_Constant_Rate',dict(
                altitude_start=h0,altitude_end=h1,air_speed=v0,climb_rate=rate)
        else:
            is_up=h1>h0
            fields=dict(altitude_start=h0,altitude_end=h1,air_speed_start=v0,air_speed_end=v1)
            fields['climb_rate' if is_up else 'descent_rate']=rate
            yield tag,('Climb' if is_up else 'Descent')+'.Linear_Speed_Constant_Rate',fields


def mission(t,analyses=None,make=None):
    import RCAIDE as R
    seg=R.Framework.Mission.Segments
    ms=R.Framework.Mission.Sequential_Segments()
    ms.tag='transport_v1'
    for tag,cls,args in specs(t):
        if make:
            s=make(seg,tag,cls,**args)
        else:
            cat,name=cls.split('.')
            s=getattr(getattr(seg,cat),name)()
            s.tag=tag
            for k,v in args.items():
                setattr(s,k,v)
        s.state.numerics.number_of_control_points=16
        if analyses is not None:
            s.analyses.extend(analyses)
        ms.append_segment(s)
    return ms


def rcaide_ranges(t):
    """RCAIDE 1.5.0 kinematic initialization and horizontal range integration only."""
    import RCAIDE as R
    m=mission(t)
    common=R.Library.Mission.Common
    result=[]
    for s in m.segments:
        s.analyses.atmosphere=R.Framework.Analyses.Atmospheric.US_Standard_1976()
        s.state.expand_rows(16)
        common.Initialize.differentials_dimensionless(s)
        s.process.initialize.conditions(s)
        if s.tag!='cruise':
            common.Initialize.differentials_altitude(s)
        common.Update.differentials_time(s)
        common.Update.linear_inertial_horizontal_position(s)
        rr=s.state.conditions.frames.inertial.aircraft_range[:,0]
        result.append(float(rr[-1]-rr[0])/1000.)
    return result


def check_actual(s,t):
    """RCAIDE solved distance is authoritative and must close segment by segment."""
    seg=s['segments']
    if [a['tag'] for a in seg]!=[a[0] for a in legs(t)]:
        raise ValueError('Segment order mismatch')
    d=[(a['range1']-a['range0'])/1000 for a in seg]
    total=s['total_air_range_km']
    if (not all(math.isfinite(v) and v>0 for v in d+[total])
            or abs(sum(d)-total)>.01 or abs(d[3]-t['cruise_range_km'])>.01
            or abs(total-ranges(t)['total_plan_km'])>.05):
        raise ValueError('Mission range did not close')
    return dict(actual_km=total,segment_km=d)
