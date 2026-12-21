from concurrent.futures import ThreadPoolExecutor
from direct import HERE, sources, run
sources['fixed-inc18']=(HERE/'fixed-inc18',4.5)
with ThreadPoolExecutor(max_workers=2) as p:
    list(p.map(lambda a:run(('fixed-inc18',a),3,210),(4.3,4.7)))
