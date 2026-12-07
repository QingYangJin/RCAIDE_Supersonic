import sys, os, json, types
SRC='D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py'
src=open(SRC,encoding='utf-8').read()
prefix=src[:src.index('# BLOCK 19')]
ns={'__file__':SRC,'__name__':'__main__','__builtins__':__builtins__}
os.chdir('D:/RCAIDE/research/boeing737_official/run/VnV/Vehicles')
exec(compile(prefix,SRC,'exec'),ns)
veh=ns['vehicle_setup']()
cfgs=ns['configs_setup'](veh)
an=ns['analyses_setup'](veh)
mp=veh.mass_properties
out={}
out['vehicle_tag']=veh.tag
for k in ['max_takeoff','takeoff','max_landing','landing','operating_empty','max_fuel','max_zero_fuel','max_payload','payload','cargo','max_cargo','min_payload']:
    out[k]=getattr(mp,k,None)
out['reference_area']=float(veh.reference_area)
out['num_passengers']=veh.number_of_passengers
out['networks']=list(veh.networks.keys())
out['configs']={t:list(getattr(c,'tag',t) for c in []) for t in []}
try:
    out['config_tags']=[c.tag for c in cfgs]
except Exception as e:
    out['config_tags']='ERR '+str(e)[:100]
try:
    cr=cfgs.cruise
    out['cruise']={'flap':getattr(cr,'flap_position',None),'slat':getattr(cr,'slat_position',None),'gear':getattr(cr,'gear',None)}
except Exception as e:
    out['cruise']='ERR '+str(e)[:100]
# tank
try:
    net=veh.networks['fuel']
    fl=list(net.fuel_lines.values())[0]
    tk=list(fl.fuel_tanks.values())[0]
    out['tank']={'class':type(tk).__name__,'net_volume':float(tk.volume_properties.net_volume),'fuel_mass':float(tk.fuel.mass_properties.mass),'density':float(tk.fuel.density)}
except Exception as e:
    out['tank']='ERR '+type(e).__name__+' '+str(e)[:120]
# analyses
try:
    out['analyses_keys']=list(an.keys()) if hasattr(an,'keys') else [k for k in vars(an) if not k.startswith('_')]
except Exception as e:
    out['analyses_keys']='ERR '+str(e)[:100]
print(json.dumps(out,indent=1,ensure_ascii=False,default=str))