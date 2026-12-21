from geometry_build import *
from geometry_build import build
d=json.loads((HERE/'screen.json').read_text())['candidate']
v,f=design_surfaces(d)
for which, obj, roots in [
 ('v',v,[(2.6,1.35),(1.65,.65),(1.2,.35),(1.0,.65),(1.45,.25)]),
 ('f',f,[(2.55,-.85),(2.35,-.30),(2.15,.15),(1.9,.15),(2.55,.15)]),
]:
 for y,z in roots:
    s=replace(obj,origin_m=(obj.origin_m[0],y,z))
    try:
        print('PASS',which,y,z,build(HERE/f'root-test-{which}',(s,))['root_checks'],flush=True)
        break
    except Exception as error:
        print(which,y,z,repr(error),flush=True)
