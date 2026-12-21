from pathlib import Path
import json
import os
import sys
import time

import numpy as np

output = Path(__file__).resolve().parent
candidate = output.parent / 'ma25-tail-trim-drag-20261207/tail-plus-1deg-outer-washout'
rcaide = output.parents[1]
optimizer = rcaide / 'Ma35_V4_CST_NSGA2'
deps = optimizer / 'runs/compromise-dependencies'
lib = deps / 'gmsh-4.15.2.data/data/lib'
os.environ['PATH'] = str(lib) + os.pathsep + os.environ['PATH']
dll = os.add_dll_directory(str(lib))
sys.path.insert(0, str(deps))
src = optimizer / 'check_compromise.py'
body = src.read_text(encoding='utf-8')
start = body.index('def layer_stack')
end = body.index('def solve', start)
geometry_hash = json.loads((candidate/'airframe/coarse/mesh.json').read_text())['geometry']['source_sha256']
with np.load(candidate / 'tagged-source-surface.npz') as data:
    points, faces = data['points'], data['triangles']
params = {'geometry': {'hash': geometry_hash}}
def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2, allow_nan=False)+'\n', encoding='utf-8')
namespace = dict(globals(), OUTPUT=output, inputs=lambda: (None, params, points, faces))
exec(compile(body[start:end], str(src), 'exec'), namespace)
results = []
for count in (24000, 32000, 40000, 56000, 80000):
    level = f'rans-mesh-{count}'
    print(level, flush=True)
    try:
        namespace['build_mesh'](level,10,None,1.0,count,False,0.,False,'vtk',20,False,True,.025,True,True)
        meta = json.loads((output/level/'mesh.json').read_text())
        if meta['nonpositive_minSICN']:
            raise ValueError(f"{meta['nonpositive_minSICN']} nonpositive-quality elements")
    except (ValueError, RuntimeError, FloatingPointError) as exc:
        results.append({'level': level, 'error': str(exc)})
        write_json(output/'rans-mesh-attempts.json', results)
        print(exc, flush=True)
    else:
        results.append({'level': level, 'quality_check': 'passed'})
        write_json(output/'rans-mesh-attempts.json', results)
        break
else:
    raise SystemExit(1)
