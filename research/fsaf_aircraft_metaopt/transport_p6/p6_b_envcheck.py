# -*- coding: utf-8 -*-
"""P6 B-line env check (re-run): transport_p6 copy must be metadata-identical to P5 v0.3."""
import os, sys, json
sys.path.insert(0, r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6')
os.chdir(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6')
for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'): os.environ[k]='1'
import design
print('design ROOT', design.ROOT)
design.verify()
from collect import metadata
m=metadata()
ref=json.load(open(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport\runs\p5_16task_s414_r2\S4_14_M018\summary.json',encoding='utf-8'))['metadata']
print('metadata equal to P5 record:', m==ref)
import torch, numpy as np
print('torch', torch.__version__, 'numpy', np.__version__)
print('python', sys.version.split()[0], sys.executable)
