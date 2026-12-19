"""Run in a dedicated worker. g2's VLM hook is process global."""
import importlib.util
import hashlib
import sys
from pathlib import Path
import numpy as np
from profile4 import mission,check_actual
from design import ROOT
from sizing import G
import calibration as C

REPO=ROOT.parents[2]
TUTORIAL=REPO/'tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py'
G2=ROOT.parent/'scripts/g2_evaluator.py'


def load(path):
    spec=importlib.util.spec_from_file_location(path.stem,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def setup(folder):
    g=load(G2)
    g.AFDIR=str(REPO/'tutorials/Airfoils_and_Polars')
    for k,f in g.AF_FILES.items():
        data=Path(g.AFDIR,f).read_bytes().replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
        if hashlib.sha256(data).hexdigest()!=g.AF_SHA[k]:
            raise ValueError('Unexpected airfoil '+f)
    g.AFOUT=str(folder/'airfoils')
    g.LEDGER=str(folder/'baseline.jsonl')
    g.CACHE=str(folder/'cache.jsonl')
    mod=load(TUTORIAL)
    g.load_ns=lambda:vars(mod)
    return g


def rescale(a,d):
    from RCAIDE.Library.Methods.Powertrain.Propulsors.Turbofan.design_turbofan import design_turbofan
    v=a.vehicle
    v.reference_area=d['area_m2']
    l=d['fuselage_m']/38.02
    b=d['span_m']/34.32
    h=d['diameter_m']/3.76
    f=next(iter(v.fuselages.values()))
    for field,factor in [(f.lengths,l),(f.heights,h)]:
        for k,val in field.items():
            if isinstance(val,(float,int)):
                field[k]=val*factor
    f.width*=h
    f.effective_diameter*=h
    f.areas.wetted*=l*h
    f.areas.front_projected*=h*h
    for seg in f.segments.values():
        seg.width*=h
        seg.height*=h
    for key,w in v.wings.items():
        w.origin=(np.array(w.origin)*[l,b,h]).tolist()
        if key=='main_wing':
            continue
        segs=list(w.segments.values())
        c=np.array([s.root_chord_percent for s in segs])*w.chords.root
        widths=np.diff([s.percent_span_location for s in segs])
        orig=w.spans.projected*np.dot(widths,(c[:-1]+c[1:])/2.)
        target=d['vtail_m2' if w.vertical else 'htail_m2']
        k=(target/orig)**.5
        w.spans.projected*=k
        w.chords.root*=k
        w.chords.tip*=k
        w.areas.reference=target
    engines=v.networks.fuel.propulsors
    if len(engines)!=2:
        raise ValueError('Expected two turbofans')
    C.apply_engine(v)
    for p in engines.values():
        design_turbofan(p)  # refresh sealevel thrust under the calibrated cycle
        ratio=d['engine_N']/p.sealevel_static_thrust
        p.design_thrust*=ratio
        design_turbofan(p)
        if not np.isclose(p.sealevel_static_thrust,d['engine_N'],rtol=.001):
            raise ValueError('Engine sizing did not close: %.1f vs %.1f' % (p.sealevel_static_thrust,d['engine_N']))
        n=p.nacelle
        for obj in (p,n):
            obj.origin=(np.array(obj.origin)*[l,b,h]).tolist()
            obj.diameter*=ratio**.5
            obj.length*=ratio**.5
        n.inlet_diameter*=ratio**.5
        n.areas.wetted*=ratio


def solve(g,t,d,record):
    from RCAIDE.Library.Mission.Common.Pre_Process.geometry import geometry_preprocess_routine
    g.reset_vlm_calls()
    lim=C.structural_limits(d)
    g.FROZEN.update(**t,enable_native_cg=False,mtow_kg=lim['mtow_kg'],
                    mzfw_kg=lim['mzfw_kg'],fuel_start_kg=d['fuel_kg'])
    record.update(structural_limits=lim)
    x=d['wing']
    _,an=g.build_env(x,g.make_airfoils(x),do_geometry=False)
    a=an['cruise']
    rescale(a,d)
    geometry_preprocess_routine(a)
    w=a.vehicle.wings.main_wing
    if not np.isclose(w.areas.reference,d['area_m2'],rtol=1e-5):
        raise ValueError('Wing area mismatch')
    tank=g.wing_tank_volume(a)
    record.update(capacity_kg=tank['max_fuel_kg'],tank_ok=bool(tank['ok']),
                  actual_areas={k:float(v.areas.reference) for k,v in a.vehicle.wings.items()})
    g.fix_mass({'cruise':a},d['oew_kg'])
    ms=mission(t,analyses=a,make=g.mk_seg)
    record['mission_calls']=1
    rr=g.extract(ms.evaluate())
    ranges=check_actual(dict(segments=[dict(tag=r['tag'],range0=r['range'][0],
                 range1=r['range'][-1]) for r in rr],
                 total_air_range_km=(rr[-1]['range'][-1]-rr[0]['range'][0])/1000.),t)
    rows,stall_error=g.stall_margin_check(w,rr,a)
    if not rows or len(rows)!=sum(r['n'] for r in rr):
        raise ValueError('Missing stall checks')
    masses=np.concatenate([r['mass'] for r in rr])
    if abs(masses[0]-d['mass_kg'])>.01 or np.max(np.diff(masses))>.01 or masses[-1]<=0:
        raise ValueError('Invalid mass history')
    fus=next(iter(a.vehicle.fuselages.values()))
    actual_geometry=dict(fuselage_len=float(fus.lengths.total),fuselage_width=float(fus.width),
                         fuselage_depth=float(getattr(fus.heights,'maximum',getattr(fus.heights,'max',0.0))),
                         span_m=float(w.spans.projected),mac_m=float(w.chords.mean_aerodynamic),
                         area_m2=float(w.areas.reference),AR=float(w.aspect_ratio),
                         htail_m2=float(a.vehicle.wings['horizontal_stabilizer'].areas.reference),
                         vtail_m2=float(a.vehicle.wings['vertical_stabilizer'].areas.reference))
    if abs(actual_geometry['fuselage_len']-d['fuselage_m'])>0.05:
        raise ValueError('Fuselage length mismatch %.3f vs %.3f' % (actual_geometry['fuselage_len'], d['fuselage_m']))
    record['actual_geometry']=actual_geometry
    record.update(**ranges,burn_kg=float(masses[0]-masses[-1]),
        throttle_min=min(r['throttle_min'] for r in rr),
        throttle_max=max(r['throttle_max'] for r in rr),
        min_thrust_N=min(min(r['thrust']) for r in rr),
        stall_ratio=min(z['margin'] for z in rows),stall_error=stall_error,
        segment_converged=[r['converged'] for r in rr])
    if not all(record['segment_converged']):
        raise ValueError('Unconverged Mission')
