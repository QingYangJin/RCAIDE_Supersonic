from geometry_build import *
from geometry_build import build
d=json.loads((HERE/'screen.json').read_text())['candidate']
for x in (75,76.5,73,77.5):
 for y,z in ((1.1,-.85),(1.55,-.85),(1.85,-.85),(2.1,-.85),(1.55,-1.15)):
    cfg=dict(d,x_f=x)
    v,f=design_surfaces(cfg)
    f=replace(f,origin_m=(x,y,z))
    try:
        print('PASS',x,y,z,build(HERE/'root-test-fin',(v,f))['root_checks'],flush=True)
        raise SystemExit(0)
    except Exception as error:
        print(x,y,z,repr(error),flush=True)
