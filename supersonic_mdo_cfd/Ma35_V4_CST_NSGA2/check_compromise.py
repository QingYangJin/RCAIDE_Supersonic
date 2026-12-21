"""Recompute the section-model polars and verify the saved skin with Gmsh/SU2."""

import argparse
import csv
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import time

import numpy as np

from nsga2.high_speed import high_speed
from nsga2.model import GRIDS, ROOT, design_at, forebody_grid, low_speed, shock_margin
from ma25_mvp.airframe import generate_airframe
from ma25_mvp.wing import Flow, build_vsp_wing


KEY = "7ef1d5b12b3d3b2d6c01c241af3b3a0fa46fcb9daab3ff4fc383851e7cee09d9"
SOURCE = ROOT / "runs" / "ma35-v4-nsga2-20261126"
REPLAY = SOURCE / "replay" / KEY
OUTPUT = ROOT / "runs" / "compromise-7ef1d5b1-verification-20261127"
SU2 = Path("D:/Program Files/SU2/SU2-v8.5.0-win64-mpi/win64-mpi/bin/SU2_CFD.exe")
MPI = Path("C:/Program Files/Microsoft MPI/Bin/mpiexec.exe")


def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def inputs():
    receipt = next(row for row in json.loads((SOURCE / "pareto_provisional.json").read_text())
                   if row["key"] == KEY)
    params = json.loads((REPLAY / "parameters.json").read_text())
    with np.load(REPLAY / "airframe.npz") as mesh:
        v, f, r = (mesh[name] for name in ("vertices", "faces", "regions"))
    digest = sha256(v.astype("<f8").tobytes() + f.astype("<i8").tobytes()
                    + r.astype("S32").tobytes()).hexdigest()
    if digest != receipt["geometry"]["hash"] or digest != params["geometry"]["hash"]:
        raise ValueError("Saved candidate geometry hash mismatch")
    return receipt, params, v, f


def polar():
    receipt, params, vertices, faces = inputs()
    design = design_at(receipt["point"])
    vehicle = build_vsp_wing(design.wing, design.junction.wing_root_y_m,
                             design.airfoil, OUTPUT / "airfoils")
    write_json(OUTPUT / "design.json", {
        "candidate": KEY,
        "geometry": params["geometry"],
        "mesh_extent_m": np.ptp(vertices, axis=0).tolist(),
        "mesh_nodes": len(vertices),
        "mesh_faces": len(faces),
        "variables": params["variables"],
        "resolved_design": params["resolved_design"],
        "optimization_receipt": receipt,
        "sources": {
            "stl_sha256": sha256((REPLAY / "airframe.stl").read_bytes()).hexdigest(),
            "run": str(SOURCE),
        },
    })
    low_angles = tuple(range(-4, 13))
    high_angles = tuple(range(0, 11))
    methods = {}
    for fidelity, grid in GRIDS.items():
        print("Recomputing", fidelity, flush=True)
        forebody = forebody_grid(design, grid["forebody"])
        allowed = tuple(alpha for alpha in high_angles if shock_margin(forebody, alpha) >= 0)
        high = high_speed(design, forebody, grid["high"], allowed, OUTPUT / fidelity / "cruise")
        for row in high:
            row["cm"] = row["forebody_cm"] + row["wing_cm"]
        low = low_speed(vehicle, design, forebody, grid, low_angles, OUTPUT / "airfoils")
        methods[fidelity] = {"ma_3p5": high, "ma_0p2": low, "grid": grid}
        write_json(OUTPUT / "engineering-polar.json", methods)
    for case, name in (("ma_3p5", "engineering-ma35"), ("ma_0p2", "engineering-ma02")):
        rows = [dict(fidelity=fidelity, **row) for fidelity, cases in methods.items()
                for row in cases[case]]
        with (OUTPUT / f"{name}.csv").open("w", newline="", encoding="ascii") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def layer_stack(vertices, faces, heights, max_relative_offset, projected_caps=False,
                graded_growth=False):
    from scipy.optimize import linprog

    triangles = vertices[faces]
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    double_area = np.linalg.norm(cross, axis=1)
    normals = cross / double_area[:, None]
    directions = np.zeros_like(vertices)
    for corner in range(3):
        np.add.at(directions, faces[:, corner], normals)
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    projection = np.einsum("ij,ikj->ik", normals, directions[faces])
    for vertex in np.unique(faces[projection < 0.01]):
        incident = normals[(faces == vertex).any(axis=1)]
        fit = linprog([0, 0, 0, -1], A_ub=np.c_[-incident, np.ones(len(incident))],
                      b_ub=np.zeros(len(incident)), bounds=[(-1, 1)] * 3 + [(0, None)],
                      method="highs")
        if not fit.success or fit.x[3] <= 1e-5:
            raise ValueError(f"No common outward layer direction at vertex {vertex}")
        directions[vertex] = fit.x[:3] / np.linalg.norm(fit.x[:3])
    max_edge = np.max(np.linalg.norm(triangles - triangles[:, [1, 2, 0]], axis=2), axis=1)
    altitude = double_area / max_edge
    if projected_caps:
        # Limit the layer offset by in-plane compression, not by the length of
        # a short edge translating along a common normal.
        edges = triangles[:, 1:] - triangles[:, :1]
        tangent = edges[:, 0] / np.linalg.norm(edges[:, 0], axis=1)[:, None]
        basis = np.stack((tangent, np.cross(normals, tangent)), axis=2)
        edge_local = edges @ basis
        direction_delta = directions[faces[:, 1:]] - directions[faces[:, :1]]
        gradients = np.linalg.solve(edge_local, direction_delta @ basis)
        strain = (gradients + gradients.swapaxes(1, 2)) * .5
        contraction = np.maximum(0.0, -np.linalg.eigvalsh(strain)[:, 0])
        altitude = 1.0 / np.maximum(contraction, 1e-12)
    local_cap = np.full(len(vertices), np.inf)
    for corner in range(3):
        np.minimum.at(local_cap, faces[:, corner], altitude)
    scale = np.minimum(1., max_relative_offset * local_cap / heights[-1])
    displacement = directions * scale[:, None]
    if projected_caps:
        edge_a = triangles[:, 1] - triangles[:, 0]
        edge_b = triangles[:, 2] - triangles[:, 0]
        for _ in range(24):
            offsets = heights[-1] * displacement[faces]
            delta_a = offsets[:, 1] - offsets[:, 0]
            delta_b = offsets[:, 2] - offsets[:, 0]
            # The prism Jacobian is linear across each triangle and quadratic
            # along the layer stack. Evaluate its minimum at each triangle vertex.
            terms = (cross, np.cross(delta_a, edge_b) + np.cross(edge_a, delta_b),
                     np.cross(delta_a, delta_b))
            c0, c1, c2 = [np.einsum("ij,ikj->ik", term, offsets) for term in terms]
            t_min = np.divide(-c1, 2 * c2, out=np.zeros_like(c1), where=c2 > 0).clip(0, 1)
            minimum = np.minimum(np.minimum(c0, c0 + c1 + c2),
                                 c0 + t_min * (c1 + t_min * c2))
            bad = (minimum <= .05 * c0).any(axis=1)
            if not bad.any():
                break
            displacement[np.unique(faces[bad])] *= 0.5
        else:
            raise ValueError("Could not ensure positive prism Jacobians throughout the collar")
    distances = np.asarray([0., *heights])[:, None] * np.linalg.norm(displacement, axis=1)
    if graded_growth:
        # Keep the first interval near its target and reduce growth in capped
        # columns so the outer interface stays fixed.
        total = distances[-1]
        count = len(heights)
        first = np.minimum(heights[0], total / count)
        powers = np.arange(count)[:, None]
        lower = np.ones_like(first)
        upper = np.full_like(first, 1.24)
        for _ in range(32):
            growth = (lower + upper) * .5
            requested = first * np.sum(growth**powers, axis=0)
            lower = np.where(requested < total, growth, lower)
            upper = np.where(requested < total, upper, growth)
        widths = ((lower + upper) * .5)**powers
        profile = np.cumsum(widths, axis=0)
        distances[1:] = profile * (total / profile[-1])
    return vertices[None, :, :] + distances[:, :, None] * directions


def build_mesh(level, algorithm, optimizer, size_scale, surface_count, parametric, jitter,
               reparameterize, decimator, boundary_layers, layer_normals, layer_collar,
               layer_offset_cap, projected_caps=False, graded_growth=False):
    import gmsh

    receipt, params, vertices, faces = inputs()
    source_faces = len(faces)
    surface_metrics = {}
    remeshed = surface_count is not None or level.startswith("mesh-remesh")
    if remeshed or parametric or jitter:
        def metrics(points, elements):
            t = points[elements]
            cross = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
            return [float(np.linalg.norm(cross, axis=1).sum() / 2),
                    float(np.einsum("ij,ij->", t[:, 0], cross) / 6)]

        surface_metrics["source_area_m2_volume_m3"] = metrics(vertices, faces)
        if parametric:
            design = design_at(receipt["point"])
            forebody = replace(design.forebody, spanwise_points=21, streamwise_points=31)
            skin, _ = generate_airframe(
                forebody, design.cargo, design.body, design.junction, design.airfoil,
                airfoil_directory=OUTPUT / "airfoils", vsp_wing=design.wing,
                chordwise_points=45, fairing_spanwise_points=19)
            points, triangles = skin.vertices, skin.faces
            surface_metrics["derived_geometry_hash"] = skin.geometry_hash
        elif remeshed:
            count = surface_count or (48000 if level == "mesh-remesh-b" else 24000)
            if decimator == "vtk":
                import pyvista as pv
                skin = pv.PolyData(vertices, np.c_[np.full(len(faces), 3), faces].ravel())
                reduced = skin.decimate(1 - count / len(faces), volume_preservation=True)
                points, triangles = np.asarray(reduced.points), reduced.faces.reshape(-1, 4)[:, 1:]
            else:
                from fast_simplification import simplify

                points, triangles = simplify(vertices, faces, target_count=count, agg=4)
            surface_metrics["decimator"] = decimator
        else:
            points, triangles = vertices, faces
        if jitter:
            directions = np.random.default_rng(6741).normal(size=points.shape)
            points = points + jitter * directions / np.linalg.norm(directions, axis=1)[:, None]
            surface_metrics["coordinate_perturbation_m"] = jitter
        edge = np.sort(triangles[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        if np.any(np.unique(edge, axis=0, return_counts=True)[1] != 2):
            raise ValueError("The derived skin is not closed")
        surface_metrics["derived_area_m2_volume_m3"] = metrics(points, triangles)
        surface_metrics["bounding_box_difference_m"] = [
            (points.min(0) - vertices.min(0)).tolist(),
            (points.max(0) - vertices.max(0)).tolist(),
        ]
        vertices, faces = points, triangles
    directory = OUTPUT / level
    directory.mkdir(exist_ok=True)
    multiplier = (0.75 if level in {"mesh-b", "mesh-remesh-b"} else 1.0) * size_scale
    padding = 180.0
    lower = vertices.min(axis=0) - [padding, padding, padding]
    upper = vertices.max(axis=0) + [padding * 1.45, padding, padding]
    gmsh.initialize()
    started = time.perf_counter()
    try:
        gmsh.model.add("compromise")
        heights = (16e-6 * np.cumsum(1.24 ** np.arange(boundary_layers))).tolist() if boundary_layers else None
        layers = (layer_stack(vertices, faces, heights, layer_offset_cap, projected_caps,
                              graded_growth)
                  if layer_collar else None)
        wall = gmsh.model.addDiscreteEntity(2)
        gmsh.model.mesh.addNodes(2, wall, np.arange(1, len(vertices) + 1),
                                 (vertices if layers is None else layers[-1]).ravel())
        gmsh.model.mesh.addElementsByType(wall, 2, [], (faces + 1).ravel())
        walls = [wall]
        if reparameterize:
            gmsh.model.mesh.classifySurfaces(np.deg2rad(35), True, True, np.deg2rad(45))
            gmsh.model.mesh.createGeometry()
            walls = [tag for _, tag in gmsh.model.getEntities(2)]
        geo = gmsh.model.geo
        layer_volumes = []
        inner_walls = walls
        if boundary_layers and layers is None:
            gmsh.option.setNumber("Geometry.ExtrudeReturnLateralEntities", 0)
            view_index = -1
            if layer_normals:
                triangles = vertices[faces]
                cross = np.cross(triangles[:, 1] - triangles[:, 0],
                                 triangles[:, 2] - triangles[:, 0])
                face_normals = cross / np.linalg.norm(cross, axis=1)[:, None]
                normals = np.zeros_like(vertices)
                for corner in range(3):
                    np.add.at(normals, faces[:, corner], face_normals)
                lengths = np.linalg.norm(normals, axis=1)
                if np.any(lengths <= 1e-12):
                    raise ValueError("An airframe vertex has no defined outward normal")
                normals /= lengths[:, None]
                view = gmsh.view.add("Outward skin normals")
                gmsh.view.addHomogeneousModelData(
                    view, 0, gmsh.model.getCurrent(), "NodeData",
                    np.arange(1, len(vertices) + 1), normals.ravel(), numComponents=3)
                view_index = gmsh.view.getIndex(view)
            extruded = geo.extrudeBoundaryLayer(
                [(2, tag) for tag in walls], [1] * boundary_layers, heights, recombine=True,
                viewIndex=view_index)
            inner_walls = [tag for dim, tag in extruded if dim == 2]
            layer_volumes = [tag for dim, tag in extruded if dim == 3]
            if len(inner_walls) != len(walls) or len(layer_volumes) != len(walls):
                raise ValueError("Could not construct a layer and outer interface for each wall")
        points = [geo.addPoint(*[upper[j] if corner & (1 << j) else lower[j]
                                 for j in range(3)], 36 * multiplier)
                  for corner in range(8)]
        quad_corners = [(0, 4, 6, 2), (1, 3, 7, 5), (0, 1, 5, 4),
                        (2, 6, 7, 3), (0, 2, 3, 1), (4, 5, 7, 6)]
        lines, farfield = {}, []
        for quad in quad_corners:
            boundary = []
            for start, end in zip(quad, quad[1:] + quad[:1]):
                key = tuple(sorted((start, end)))
                if key not in lines:
                    lines[key] = geo.addLine(points[key[0]], points[key[1]])
                boundary.append(lines[key] if start < end else -lines[key])
            farfield.append(geo.addPlaneSurface([geo.addCurveLoop(boundary)]))
        outer = geo.addSurfaceLoop(farfield)
        inner = geo.addSurfaceLoop(inner_walls)
        volume = geo.addVolume([outer, inner])
        geo.synchronize()
        gmsh.model.addPhysicalGroup(2, farfield, name="farfield")
        gmsh.option.setNumber("General.NumThreads", 4)
        gmsh.option.setNumber("Mesh.Algorithm3D", algorithm)
        if level == "mesh-probe" or remeshed or parametric or optimizer or jitter or reparameterize:
            gmsh.option.setNumber("Mesh.Optimize", 0)
            gmsh.option.setNumber("Mesh.OptimizeThreshold", 0.02)
        gmsh.option.setNumber("Mesh.MeshSizeMin", 0.5 * multiplier)
        gmsh.option.setNumber("Mesh.MeshSizeMax", 36 * multiplier)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
        field = gmsh.model.mesh.field
        box = field.add("Box")
        for name, value in dict(VIn=4.5 * multiplier, VOut=36 * multiplier,
                                XMin=-32, XMax=157, YMin=-52, YMax=52,
                                ZMin=-38, ZMax=38, Thickness=48).items():
            field.setNumber(box, name, value)
        field.setAsBackgroundMesh(box)
        if reparameterize:
            wall_size = field.add("Constant")
            field.setNumber(wall_size, "VIn", 0.45 * multiplier)
            field.setNumber(wall_size, "VOut", 1e22)
            field.setNumbers(wall_size, "SurfacesList", walls)
            combined = field.add("Min")
            field.setNumbers(combined, "FieldsList", [wall_size, box])
            field.setAsBackgroundMesh(combined)
            gmsh.option.setNumber("Mesh.MeshSizeMin", 0.08 * multiplier)
        gmsh.model.mesh.generate(3)
        if optimizer:
            gmsh.model.mesh.optimize(optimizer, force=True, niter=2, dimTags=[(3, volume)])
        if layers is not None:
            from scipy.spatial import cKDTree

            interface_faces = gmsh.model.mesh.getElementsByType(2, wall)[1].reshape(-1, 3)
            node_tags, coords, _ = gmsh.model.mesh.getNodes()
            distances, indices = cKDTree(coords.reshape(-1, 3)).query(layers[-1])
            top_ids = node_tags[indices]
            if (len(interface_faces) != len(faces)
                    or np.max(distances) > 1e-10
                    or set(map(frozenset, interface_faces)) != set(map(frozenset, top_ids[faces]))):
                raise ValueError(
                    f"Gmsh changed the prism-to-tetrahedron interface ({len(faces)} to "
                    f"{len(interface_faces)} faces, maximum node displacement {max(distances):.3g} m)")
            solid_wall = gmsh.model.addDiscreteEntity(2)
            layer_region = gmsh.model.addDiscreteEntity(3, boundary=[-solid_wall, wall])
            begin = int(gmsh.model.mesh.getMaxNodeTag()) + 1
            layer_ids = np.arange(begin, begin + len(vertices) * boundary_layers,
                                  dtype=np.uint64).reshape(boundary_layers, -1)
            gmsh.model.mesh.addNodes(2, solid_wall, layer_ids[0], layers[0].ravel())
            gmsh.model.mesh.addNodes(3, layer_region, layer_ids[1:].ravel(), layers[1:-1].ravel())
            gmsh.model.mesh.addElementsByType(solid_wall, 2, [], layer_ids[0][faces].ravel())
            matched_ids = np.vstack((layer_ids, top_ids))
            elements = np.concatenate((matched_ids[:-1, faces], matched_ids[1:, faces]), axis=2)
            gmsh.model.mesh.addElementsByType(layer_region, 6, [], elements.ravel())
            walls = [solid_wall]
            layer_volumes = [layer_region]
            surface_metrics["first_layer_displacement_m_quantiles"] = np.quantile(
                np.linalg.norm(layers[1] - layers[0], axis=1), [0, .01, .5, 1]).tolist()
        gmsh.model.addPhysicalGroup(2, walls, name="airframe")
        gmsh.model.addPhysicalGroup(3, [volume, *layer_volumes], name="fluid")
        tags = gmsh.model.mesh.getElementsByType(4, volume)[0]
        prisms = gmsh.model.mesh.getElementsByType(6)[0]
        wall_elements = sum(len(gmsh.model.mesh.getElementsByType(2, tag)[0]) for tag in walls)
        if (len(tags) == 0 or (boundary_layers and len(prisms) == 0)
                or (not reparameterize and wall_elements < len(faces))):
            raise RuntimeError("Fluid volume or airframe faces were lost")
        quality = np.asarray(gmsh.model.mesh.getElementQualities(
            np.r_[tags, prisms], "minSICN"))
        gmsh.write(str(directory / "fluid.su2"))
        write_json(directory / "mesh.json", {
            "geometry_hash": params["geometry"]["hash"],
            "gmsh_version": gmsh.__version__,
            "algorithm_3d": algorithm,
            "optimizer": optimizer,
            "reparameterized": reparameterize,
            "size_multiplier": multiplier,
            "surface_source": "parametric" if parametric else "simplified" if remeshed else "saved",
            "domain_bounds_m": [lower.tolist(), upper.tolist()],
            "tetrahedra": len(tags),
            "prisms": len(prisms),
            "layer_heights_m": heights,
            "specified_layer_normals": layer_normals,
            "explicit_prism_collar": layer_collar,
            "projected_layer_caps": projected_caps,
            "graded_growth": graded_growth,
            "airframe_triangles": wall_elements,
            "source_airframe_triangles": source_faces,
            "surface_metrics": surface_metrics,
            "nodes": len(gmsh.model.mesh.getNodes()[0]),
            "minSICN_quantiles": np.quantile(quality, [0, .01, .05, .5, 1]).tolist(),
            "nonpositive_minSICN": int((quality <= 0).sum()),
            "nonpositive_tetrahedra": int((quality[:len(tags)] <= 0).sum()),
            "nonpositive_prisms": int((quality[len(tags):] <= 0).sum()),
            "elapsed_seconds": time.perf_counter() - started,
        })
    finally:
        gmsh.finalize()


def solve(level, mach, alpha, iterations, ranks, second_order, threads, cfl, label,
          restart_case=None, limiter_iter=None, flux="ROE", turbulence=None,
          gradient="WEIGHTED_LEAST_SQUARES", incompressible=False, mg_levels=0,
          limiter_coefficient=None, linear_preconditioner="ILU", adaptive_cfl=None,
          limiter="VENKATAKRISHNAN"):
    _, params, _, _ = inputs()
    folder = OUTPUT / level
    meta = json.loads((folder / "mesh.json").read_text())
    if meta["geometry_hash"] != params["geometry"]["hash"]:
        raise ValueError("Mesh provenance does not match the candidate geometry")
    if meta["nonpositive_minSICN"] != 0:
        raise ValueError("Mesh contains nonpositive-quality tetrahedra")
    if turbulence and not meta.get("prisms"):
        raise ValueError("RANS verification requires a near-wall prism region")
    scheme = "m2" if second_order else "m1"
    directory = folder / f"m{mach:g}-a{alpha:+g}-{scheme}{'-' + label if label else ''}"
    directory.mkdir(exist_ok=True)
    wing = params["resolved_design"]["wing"]
    ox, oy, oz = wing["moment_origin"]
    flow = Flow(mach, alpha) if mach == 3.5 else Flow(mach, alpha, 288.15, 1.225)
    pressure = flow.density_kg_m3 * 287.05 * flow.temperature_k
    config = {
        "SOLVER": "EULER", "MATH_PROBLEM": "DIRECT", "MACH_NUMBER": mach, "AOA": alpha,
        "SIDESLIP_ANGLE": 0, "SYSTEM_MEASUREMENTS": "SI",
        "FREESTREAM_PRESSURE": pressure, "FREESTREAM_TEMPERATURE": flow.temperature_k,
        "REF_ORIGIN_MOMENT_X": ox, "REF_ORIGIN_MOMENT_Y": oy, "REF_ORIGIN_MOMENT_Z": oz,
        "REF_LENGTH": wing["cref"], "REF_AREA": wing["sref"],
        "MARKER_EULER": "( airframe )", "MARKER_FAR": "( farfield )",
        "MARKER_MONITORING": "( airframe )", "MARKER_PLOTTING": "( airframe )",
        "NUM_METHOD_GRAD": gradient, "CFL_NUMBER": cfl,
        "ITER": iterations, "CONV_NUM_METHOD_FLOW": flux,
        "MUSCL_FLOW": "YES" if second_order else "NO", "SLOPE_LIMITER_FLOW": limiter,
        "TIME_DISCRE_FLOW": "EULER_IMPLICIT", "LINEAR_SOLVER": "FGMRES",
        "LINEAR_SOLVER_PREC": linear_preconditioner,
        "LINEAR_SOLVER_ITER": 8, "LINEAR_SOLVER_ERROR": "1E-5",
        "MESH_FILENAME": "../fluid.su2", "MESH_FORMAT": "SU2",
        "CONV_FILENAME": "history", "RESTART_FILENAME": "restart.dat",
        "OUTPUT_FILES": "( RESTART )", "HISTORY_OUTPUT": "( ITER, RMS_RES, AERO_COEFF )",
        "SCREEN_OUTPUT": "( INNER_ITER, RMS_DENSITY, LIFT, DRAG )",
        "SCREEN_WRT_FREQ_INNER": 25, "CONV_RESIDUAL_MINVAL": -9,
    }
    if label:
        config["REF_DIMENSIONALIZATION"] = "FREESTREAM_VEL_EQ_ONE"
    if incompressible:
        speed = mach * np.sqrt(1.4 * 287.05 * flow.temperature_k)
        rad = np.deg2rad(alpha)
        config.update({
            "SOLVER": "INC_EULER",
            "INC_DENSITY_INIT": flow.density_kg_m3,
            "INC_VELOCITY_INIT": f"( {speed * np.cos(rad)}, 0, {speed * np.sin(rad)} )",
            "INC_TEMPERATURE_INIT": flow.temperature_k,
            "INC_NONDIM": "INITIAL_VALUES",
            "REF_VELOCITY": speed,
            "CONV_NUM_METHOD_FLOW": "FDS",
            "SCREEN_OUTPUT": "( INNER_ITER, RMS_PRESSURE, LIFT, DRAG )",
        })
    if flux == "JST":
        config["MUSCL_FLOW"] = "NO"
    if mg_levels:
        config["MGLEVEL"] = mg_levels
    if adaptive_cfl:
        config["CFL_ADAPT"] = "YES"
        config["CFL_ADAPT_PARAM"] = f"( 0.7, 1.12, 1.0, {adaptive_cfl}, 0.05, 10 )"
    if limiter_coefficient is not None:
        config["VENKAT_LIMITER_COEFF"] = limiter_coefficient
    if turbulence:
        viscosity = 1.716e-5 * (flow.temperature_k / 273.15)**1.5 * (
            (273.15 + 110.4) / (flow.temperature_k + 110.4))
        speed = mach * np.sqrt(1.4 * 287.05 * flow.temperature_k)
        config.update({
            "SOLVER": "RANS", "KIND_TURB_MODEL": turbulence, "VISCOSITY_MODEL": "SUTHERLAND",
            "INIT_OPTION": "TD_CONDITIONS", "REYNOLDS_LENGTH": wing["cref"],
            "REYNOLDS_NUMBER": flow.density_kg_m3 * speed * wing["cref"] / viscosity,
            "MARKER_HEATFLUX": "( airframe, 0.0 )",
            "CFL_REDUCTION_TURB": 0.3,
            "VOLUME_OUTPUT": "( COORDINATES, SOLUTION, PRIMITIVE )",
            "WRT_FORCES_BREAKDOWN": "YES",
            "OUTPUT_FILES": "( RESTART, SURFACE_CSV, SURFACE_PARAVIEW )",
        })
        config.pop("MARKER_EULER")
        if incompressible:
            config.update({
                "SOLVER": "INC_RANS",
                "VISCOSITY_MODEL": "CONSTANT_VISCOSITY",
                "MU_CONSTANT": viscosity,
                "INC_ENERGY_EQUATION": "NO",
            })
    if restart_case:
        if not (folder / restart_case / "restart.dat").is_file() or restart_case == directory.name:
            raise ValueError("Restart must come from another case on the same mesh")
        config["RESTART_SOL"] = "YES"
        config["SOLUTION_FILENAME"] = f"../{restart_case}/restart.dat"
    if limiter_iter:
        config["LIMITER_ITER"] = limiter_iter
    (directory / "case.cfg").write_text(
        "".join(f"{key}= {value}\n" for key, value in config.items()), encoding="ascii"
    )
    command = [str(SU2), "-t", str(threads), "case.cfg"]
    if ranks > 1:
        command = [str(MPI), "-n", str(ranks), *command]
    print(f"SU2 {level} Ma={mach} alpha={alpha} {scheme}, ranks={ranks}", flush=True)
    with (directory / "solver.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, cwd=directory)
    logfile = (directory / "solver.log").read_text(errors="replace")
    solver = f"RANS {turbulence}" if turbulence else "Euler"
    if incompressible:
        solver = f"Incompressible {solver}"
    status = {"level": level, "mach": mach, "alpha": alpha, "order": 2 if second_order else 1,
              "ranks": ranks, "threads": threads, "cfl": cfl,
              "solver": solver, "flux": config["CONV_NUM_METHOD_FLOW"],
              "exit_code": result.returncode}
    nonphysical = re.findall(r"There (?:is|are)\s+(\d+)\s+non-physical", logfile, re.I)
    status["nonphysical_points"] = sum(map(int, nonphysical))
    history = directory / "history.csv"
    if history.is_file():
        with history.open(newline="") as stream:
            rows = [{k.strip(): float(v) for k, v in row.items()}
                    for row in csv.DictReader(stream, skipinitialspace=True)]
        if rows:
            last = rows[-1]
            status["iterations"] = len(rows)
            status["last_history"] = last
            status["last_50_span"] = {
                key: float(np.ptp([row[key] for row in rows[-50:]]))
                for key in ("CL", "CD", "rms[Rho]", "rms[P]") if key in last
            }
    write_json(directory / "result.json", status)
    if result.returncode:
        raise RuntimeError(f"SU2 exit {result.returncode}; see {directory / 'solver.log'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("polar", "mesh", "solve"))
    parser.add_argument("--level", default="mesh-a")
    parser.add_argument("--algorithm", type=int, choices=(1, 4, 10), default=10)
    parser.add_argument("--optimizer", choices=("Netgen", "Relocate3D", "UntangleTets"))
    parser.add_argument("--size-scale", type=float, default=1.0)
    parser.add_argument("--surface-count", type=int)
    parser.add_argument("--decimator", choices=("quadric", "vtk"), default="quadric")
    parser.add_argument("--parametric", action="store_true")
    parser.add_argument("--reparameterize", action="store_true")
    parser.add_argument("--boundary-layers", type=int, default=0)
    parser.add_argument("--layer-normals", action="store_true")
    parser.add_argument("--layer-collar", action="store_true")
    parser.add_argument("--layer-offset-cap", type=float, default=0.10)
    parser.add_argument("--projected-layer-caps", action="store_true")
    parser.add_argument("--graded-layer-growth", action="store_true")
    parser.add_argument("--surface-jitter", type=float, default=0.0)
    parser.add_argument("--mach", type=float, choices=(.2, 3.5), default=3.5)
    parser.add_argument("--alpha", type=float, default=2)
    parser.add_argument("--iterations", type=int, default=600)
    parser.add_argument("--ranks", type=int, default=1)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--cfl", type=float, default=2.0)
    parser.add_argument("--label", default="")
    parser.add_argument("--restart-case")
    parser.add_argument("--limiter-iter", type=int)
    parser.add_argument("--flux", choices=("ROE", "AUSMPLUSUP2", "JST"), default="ROE")
    parser.add_argument("--gradient", choices=("WEIGHTED_LEAST_SQUARES", "GREEN_GAUSS"),
                        default="WEIGHTED_LEAST_SQUARES")
    parser.add_argument("--rans", nargs="?", choices=("SST", "SA"), const="SST")
    parser.add_argument("--incompressible", action="store_true")
    parser.add_argument("--mg-levels", type=int, choices=(0, 1, 2), default=0)
    parser.add_argument("--linear-preconditioner", choices=("ILU", "LINELET"), default="ILU")
    parser.add_argument("--adaptive-cfl-max", type=float)
    parser.add_argument("--limiter-coefficient", type=float)
    parser.add_argument("--limiter", choices=("VENKATAKRISHNAN", "VENKATAKRISHNAN_WANG"),
                        default="VENKATAKRISHNAN")
    parser.add_argument("--second-order", action="store_true")
    args = parser.parse_args()
    if args.incompressible and (args.mach != .2 or not args.label or args.flux != "ROE"):
        parser.error("The incompressible FDS solver requires Mach 0.2 and a case label")
    if args.flux == "JST" and not args.second_order:
        parser.error("Label JST as a higher-order centered scheme with --second-order")
    if args.limiter_coefficient is not None and not (
            args.second_order and args.flux != "JST" and 0 < args.limiter_coefficient <= 1):
        parser.error("A limiter coefficient in (0, 1] requires second-order upwind flow")
    if args.adaptive_cfl_max is not None and not 1 <= args.cfl <= args.adaptive_cfl_max:
        parser.error("Expected 1 <= CFL <= the adaptive CFL maximum")
    if not re.fullmatch(r"mesh-[a-z0-9-]+", args.level) or args.size_scale <= 0:
        parser.error("Expected a mesh-* folder name and a positive size scale")
    if args.surface_count is not None and args.surface_count < 4:
        parser.error("Expected at least four surface triangles")
    if args.surface_jitter < 0 or not np.isfinite(args.surface_jitter):
        parser.error("Expected a finite, nonnegative surface perturbation")
    if args.label and not re.fullmatch(r"[a-z0-9-]+", args.label):
        parser.error("Expected a lowercase alphanumeric case label")
    if args.restart_case and not re.fullmatch(r"m[0-9.]+-a[+-][0-9.]+-m[12](?:-[a-z0-9-]+)?",
                                               args.restart_case):
        parser.error("Expected the name of an existing case folder on the same mesh")
    if not 0 <= args.boundary_layers <= 50:
        parser.error("Expected a boundary layer count from 0 to 50")
    if args.layer_normals and (args.reparameterize or not args.boundary_layers):
        parser.error("Specified normals require layers on the source triangulation")
    if args.layer_collar and (args.reparameterize or args.layer_normals or args.boundary_layers < 2):
        parser.error("An explicit collar requires at least two layers on the source triangulation")
    if args.projected_layer_caps and not args.layer_collar:
        parser.error("Projected thickness caps require an explicit prism collar")
    if args.graded_layer_growth and not args.projected_layer_caps:
        parser.error("Graded layer growth requires projected thickness caps")
    if not 0 < args.layer_offset_cap <= 0.3:
        parser.error("Expected a layer offset cap in (0, 0.3]")
    OUTPUT.mkdir(exist_ok=True)
    if args.task == "polar":
        polar()
    elif args.task == "mesh":
        build_mesh(args.level, args.algorithm, args.optimizer, args.size_scale,
                   args.surface_count, args.parametric, args.surface_jitter, args.reparameterize,
                   args.decimator, args.boundary_layers, args.layer_normals, args.layer_collar,
                   args.layer_offset_cap, args.projected_layer_caps, args.graded_layer_growth)
    else:
        solve(args.level, args.mach, args.alpha, args.iterations, args.ranks,
              args.second_order, args.threads, args.cfl, args.label, args.restart_case,
              args.limiter_iter, args.flux, args.rans, args.gradient, args.incompressible,
              args.mg_levels, args.limiter_coefficient, args.linear_preconditioner,
              args.adaptive_cfl_max, args.limiter)
