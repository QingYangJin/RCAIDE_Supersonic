from batch import ROOT, solve

base = ROOT/'m0288-a500'
mesh = ROOT/'shape-tail-r+30-l+12.48'/'airframe'/'coarse'/'fluid.su2'
assert mesh.is_file()
solve('m0288-a500-tail-r30-l12p48', base, {'ITER':'1100','CFL_NUMBER':'1.0'}, mesh=mesh, ranks=3)
