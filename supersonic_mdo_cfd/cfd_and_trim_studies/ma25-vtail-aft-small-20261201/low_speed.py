"""Apply the previous low-speed model to the smaller tail and its new arm."""
import numpy as np
from analyse import ROOT, OLD, TAIL_MASS, baseline, read_json, write_csv
import screen as previous

old_properties=previous.properties
old_mass_model=previous.mass_model

def evaluate(folder):
    geometry=read_json(folder/'geometry.json')['installed_surfaces']
    vt,fin=(geometry[tag] for tag in ('vertical_tail','ventral_fin'))
    d=read_json(folder/'design.json')
    def properties(params,mach):
        p=old_properties(params,mach)
        active_area=vt['lift_area_m2']+vt['side_area_m2']
        p.update(area=active_area,
                 cz=np.sqrt(vt['lift_area_m2']/active_area),
                 cy=np.sqrt(vt['side_area_m2']/active_area),
                 x=vt['lift_x_m']-(.25*p['cbar'] if mach<=1.2 else 0.),
                 f_area=fin['side_area_m2'],
                 x_f=fin['side_x_m'])
        return p
    old_param=read_json(OLD/'recommended/design.json')
    bmass,bmoment,_=old_mass_model(old_param)
    m_new=TAIL_MASS*vt['wetted_m2']/baseline['wetted_m2']
    dry=bmass-TAIL_MASS+m_new
    moment=bmoment-TAIL_MASS*baseline['lift_x_m']+m_new*vt['lift_x_m']
    previous.properties=properties
    rows=[]
    for k in ('rotation','takeoff_oei','approach','go_around'):
        fuel=previous.STAGES[k][2]
        ends=previous.envelope(fuel,dry,moment,0.)
        e=ends[1 if k in ('rotation','takeoff_oei') else 0]
        c=previous.solve(d,k,e['cg'],dry+fuel)
        rows.append(dict(case=folder.name,stage=k,**c))
    return rows

if __name__=='__main__':
    rows=[]
    for name in ('area-271-aft-0','area-165-aft-5','area-135-aft-5'):
        rows.extend(evaluate(ROOT/name))
    write_csv(ROOT/'low-speed-screen.csv',rows)

