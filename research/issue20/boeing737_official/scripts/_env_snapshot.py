# -*- coding: utf-8 -*-
"""B0: 记录两套环境的实际 import 路径/版本/依赖快照。"""
import json, os, sys, platform, importlib

def snap(tag, extra=None):
    d = {"tag": tag, "python": sys.version, "executable": sys.executable,
         "platform": platform.platform(), "cwd": os.getcwd()}
    pkgs = {}
    try:
        import importlib.metadata as md
        for dist in md.distributions():
            try:
                n = dist.metadata["Name"]
                if n: pkgs[n.lower()] = dist.version
            except Exception: pass
    except Exception as e:
        d["pkg_err"] = str(e)
    d["n_dists"] = len(pkgs)
    d["dists"] = dict(sorted(pkgs.items()))
    try:
        import RCAIDE
        d["RCAIDE_file"] = RCAIDE.__file__
        d["RCAIDE_version"] = getattr(RCAIDE, "__version__", None)
    except Exception as e:
        d["RCAIDE_err"] = str(e)
    for m in ("numpy","scipy","matplotlib","pandas","vtk","pyvista","trimesh","shapely","h5py","sklearn"):
        try:
            mm = importlib.import_module(m)
            d[m] = getattr(mm, "__version__", "?")
        except Exception as e:
            d[m] = "ERR:" + str(e)[:60]
    if extra: d.update(extra)
    return d

if __name__ == "__main__":
    tag = sys.argv[1]
    out = sys.argv[2]
    d = snap(tag)
    json.dump(d, open(out, "w"), indent=1, ensure_ascii=False)
    print("OK", tag, "n_dists", d["n_dists"], "RCAIDE", d.get("RCAIDE_version"), d.get("RCAIDE_file"))
