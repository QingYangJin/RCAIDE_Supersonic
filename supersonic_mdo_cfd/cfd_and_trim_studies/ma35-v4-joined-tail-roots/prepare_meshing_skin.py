"""Prepare an optional Gmsh skin and check its deviation from the CST shell."""

import argparse
import json
import math
import sys
from pathlib import Path

def prepare(source, destination, deps, max_error=0.001):
    sys.path.append(str(deps))
    from meshlib import mrmeshpy as mr

    original = mr.loadMesh(source)
    candidate = mr.loadMesh(source)
    options = mr.DecimateSettings()
    options.maxError = max_error
    options.maxEdgeLen = 0.9
    options.maxAngleChange = 0.25
    options.maxTriangleAspectRatio = 10
    options.preventNormalFlips = True
    options.packMesh = True
    if max_error:
        mr.decimateMesh(candidate, options)

    part = mr.MeshPart(candidate)
    result = {
        "source": source.name,
        "output": destination.name,
        "source_triangles": original.topology.numValidFaces(),
        "triangles": candidate.topology.numValidFaces(),
        "closed": candidate.topology.isClosed(),
        "components": len(mr.MeshComponents.getAllComponents(part)),
        "source_volume_m3": original.volume(),
        "volume_m3": candidate.volume(),
        "self_intersecting_triangles": mr.findSelfCollidingTrianglesBS(part).count(),
        "max_bidirectional_vertex_to_surface_m": math.sqrt(
            mr.findMaxDistanceSq(mr.MeshPart(original), part)),
        "vertex_distance_limit_m": 0.002,
    }
    if (not result["closed"] or result["components"] != 1 or result["volume_m3"] <= 0
            or result["self_intersecting_triangles"]
            or result["max_bidirectional_vertex_to_surface_m"] > result["vertex_distance_limit_m"]):
        raise ValueError(json.dumps(result, indent=2))
    mr.saveMesh(candidate, destination)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--deps", type=Path, default=Path("../tail-junction-deps"))
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    result = json.dumps(prepare(args.source, args.destination, args.deps), indent=2)
    if args.receipt:
        args.receipt.write_text(result + "\n", encoding="utf-8")
    print(result)
