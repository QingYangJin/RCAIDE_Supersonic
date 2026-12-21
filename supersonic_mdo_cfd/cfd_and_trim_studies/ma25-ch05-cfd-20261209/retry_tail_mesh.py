"""Run a serial-volume-mesher retry on the already generated V-tail surface."""
import os
import sys
from batch import ROOT
from tail_cases import load_builder

if __name__ == "__main__":
    builder = load_builder()
    prior = ROOT / "shape-tail-r-5-l-5"
    shape = ROOT / "shape-tail-r-5-l-5-serial"
    shape.mkdir(exist_ok=False)
    os.link(prior / "airframe.stl", shape / "airframe.stl")
    os.link(prior / "deflection.json", shape / "deflection.json")
    builder.mesh_only(shape.name, 1)
