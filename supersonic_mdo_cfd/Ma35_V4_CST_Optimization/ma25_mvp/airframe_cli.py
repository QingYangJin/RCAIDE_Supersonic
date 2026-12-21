"""Export the parameterized Ma25 outer mold line and its geometry checks."""

import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from .airframe import AIRFRAME_FOREBODY, BodyCST, Junction, generate_airframe, vsp_references
from .tail_attachment import TailPlacement
from .tail_surfaces import TailFoil, TailSurface
from .vsp_baseline import read_v4, read_v4_tail
from .wing import WingPlanform
from .wing_cst import WingCST


def _write_stl(path, model):
    triangles = model.vertices[model.faces].astype("<f4")
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    magnitude = np.linalg.norm(normals, axis=1)
    if np.any(magnitude <= 0):
        raise ValueError("STL float32 conversion collapses a surface triangle")
    facets = np.zeros(len(triangles), dtype=[("normal", "<f4", (3,)),
                                             ("vertices", "<f4", (3, 3)), ("attributes", "<u2")])
    facets["normal"] = normals / magnitude[:, None]
    facets["vertices"] = triangles
    with path.open("wb") as stream:
        header = b"Ma25 main airframe outer mold line; dimensions in meters"
        stream.write(header.ljust(80, b"\0"))
        stream.write(len(facets).to_bytes(4, "little"))
        facets.tofile(stream)


def _plot(path, model, cargo):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection
    from matplotlib.patches import Patch, Rectangle
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    triangle = model.vertices[model.faces]
    components = (
        (np.char.startswith(model.regions, "forebody_") & (model.regions != "forebody_transition"),
         "Waverider forebody", "#0072B2", "#00456d"),
        (np.isin(model.regions, ["forebody_transition", "fuselage"]),
         "Fuselage", "#73838e", "#46525b"),
        (np.char.startswith(model.regions, "wing_body") | np.char.startswith(model.regions, "fairing"),
         "Wing-body blend", "#D55E00", "#672e0b"),
        (np.isin(model.regions, ["main_wing", "wing_tip", "wing_trailing_edge"]),
         "Main wing", "#009E73", "#075f47"),
        (np.char.startswith(model.regions, "vertical_tail_"), "Vertical tails", "#ac447c", "#753153"),
        (np.char.startswith(model.regions, "ventral_fin_"), "Ventral fins", "#b58a00", "#765d00"),
    )
    components = [component for component in components if np.any(component[0])]
    fig = plt.figure(figsize=(12, 8), layout="constrained")
    layout = fig.add_gridspec(3, 2, height_ratios=(4, 3, 1.25))
    perspective = fig.add_subplot(layout[:2, 0], projection="3d")
    plan = fig.add_subplot(layout[:2, 1])
    side = fig.add_subplot(layout[2, :])
    face_colors = np.empty(len(triangle), dtype="U7")
    for mask, _, color, _ in components:
        face_colors[mask] = color
    perspective.add_collection3d(Poly3DCollection(
        triangle, facecolors=face_colors, edgecolors="none", antialiased=False))
    minimum = model.vertices.min(axis=0)
    maximum = model.vertices.max(axis=0)
    perspective.set(xlim=(minimum[0], maximum[0]), ylim=(minimum[1], maximum[1]),
                    zlim=(minimum[2], maximum[2]), title="External surface")
    perspective.set_box_aspect(maximum - minimum)
    perspective.set_axis_off()
    perspective.view_init(27, -121)
    perspective.legend(handles=[Patch(facecolor=color, edgecolor=edge, label=name)
                                for _, name, color, edge in components],
                       loc="upper left", frameon=False, fontsize=9)
    for ax, axis, label in ((plan, 1, "Y (m)"), (side, 2, "Z (m)")):
        # Draw guides over the projected mesh without alpha stacking at triangle edges.
        for mask, _, color, _ in components:
            ax.add_collection(PolyCollection(triangle[mask][:, :, [0, axis]],
                                             facecolors=color, edgecolors="none",
                                             antialiased=False))
        ax.set(xlim=(minimum[0] - 2, maximum[0] + 2),
               ylim=(minimum[axis] - 1, maximum[axis] + 1), xlabel="X aft (m)", ylabel=label)
        ax.set_aspect("equal", adjustable="box")
        ax.axvline(model.forebody_tail_x_m, color="#333333", linestyle=":", linewidth=1)
        ax.axvline(model.wing_root_le_m[0], color="#333333", linestyle="--", linewidth=1)
    plan.set_title("Plan view")
    plan.plot(model.wing_root_le_m[0], model.wing_root_le_m[1], marker="o",
              markeredgecolor="#1f1f1f", markerfacecolor="white", label="Wing root LE")
    plan.legend(loc="lower left", fontsize=8)
    side.set_title("Side view with VSP cargo envelope")
    side.add_patch(Rectangle((cargo.x_min_m, cargo.z_min_m), cargo.length_m, cargo.height_m,
                             facecolor="none", edgecolor="white", linewidth=1.6))
    side.add_patch(Rectangle((cargo.x_min_m, cargo.z_min_m), cargo.length_m, cargo.height_m,
                             facecolor="none", edgecolor="#222222", linestyle="--", linewidth=1))
    fig.savefig(path, dpi=170, facecolor="white")
    plt.close(fig)


def _tail_plot(path, model):
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    tri = model.vertices[model.faces]
    tails = np.char.startswith(model.regions, "vertical_tail_")
    fins = np.char.startswith(model.regions, "ventral_fin_")
    focus = tails | fins
    ends = tri[focus].reshape(-1, 3)
    lo = ends.min(axis=0) - [3., 2., 1.]
    hi = ends.max(axis=0) + [1., 2., 1.]
    context = (tri.min(axis=1) >= lo).all(axis=1) & (tri.max(axis=1) <= hi).all(axis=1)
    selected = context | focus
    colors = np.repeat("#aeb7bd", len(tri))
    colors[tails], colors[fins] = "#ac447c", "#b58a00"
    fig = plt.figure(figsize=(10, 5.1), layout="constrained")
    rear = fig.add_subplot(1, 2, 1, projection="3d")
    rear.add_collection3d(Poly3DCollection(tri[selected], facecolors=colors[selected],
                                           edgecolors="none", antialiased=False))
    rear.set(xlim=(lo[0], hi[0]), ylim=(lo[1], hi[1]), zlim=(lo[2], hi[2]),
             title="Aft quarter | tail detail")
    rear.set_box_aspect(hi - lo)
    rear.set_proj_type("ortho")
    rear.view_init(elev=17, azim=-35)
    rear.set_axis_off()
    end = fig.add_subplot(1, 2, 2)
    for mask in (context & ~focus, tails, fins):
        end.add_collection(PolyCollection(tri[mask][:, :, 1:], facecolors=colors[mask],
                                          edgecolors="none", antialiased=False))
    end.set(xlim=(lo[1], hi[1]), ylim=(lo[2], hi[2]), xlabel="Y right (m)", ylabel="Z up (m)",
            title="Rear projection | tail detail")
    end.set_aspect("equal", adjustable="box")
    end.grid(alpha=.15)
    for mask, label, ytext in ((tails, "Vertical tails", 5.8), (fins, "Ventral fins", -4.7)):
        if np.any(mask):
            points = tri[mask].reshape(-1, 3)
            point = points[(points[:, 1] > 0) & (np.abs(points[:, 2]) >
                                                  .65 * np.abs(points[:, 2]).max())].mean(axis=0)
            end.annotate(label, point[1:], xytext=(0, ytext), ha="center",
                         arrowprops={"arrowstyle": "-", "color": "#292e34"})
    fig.savefig(path, dpi=170, facecolor="white")
    plt.close(fig)


def export_airframe(vsp, output, parameters):
    envelope, vsp_cargo, source_hash = vsp_references(vsp)
    parameters = dict(parameters)
    profile = parameters.pop("baseline_profile", "v4" if vsp.stem.lower() == "ma35v4" else "legacy")
    replay_hash = parameters.pop("baseline_sha256", None)
    if replay_hash is not None and replay_hash != source_hash:
        raise ValueError("Geometry replay requires the original VSP baseline hash")
    vsp_wing = None
    tail_parameters = parameters.pop("tail_surfaces", None)
    tail_surfaces, tail_refs = (), {}
    join_tail_roots = parameters.pop("join_tail_roots", False)
    tail_placement = parameters.pop("tail_placement", {})
    body_defaults, junction_defaults = BodyCST(), Junction()
    forebody_defaults = AIRFRAME_FOREBODY
    if profile == "v4":
        vsp_wing, bounds, stations = read_v4(vsp, source_hash)
        if tail_parameters or (tail_parameters is None and (join_tail_roots or tail_placement)):
            tail_surfaces, tail_refs = read_v4_tail(vsp, source_hash)
        x0, length = bounds["X_Min"], bounds["X_Len"]
        half_width = bounds["Y_Len"] / 2
        half_height = bounds["Z_Len"] / 2
        forebody_defaults = replace(AIRFRAME_FOREBODY,
                                    axial_offset_m=x0 - AIRFRAME_FOREBODY.leading_station,
                                    tail_width_m=bounds["Y_Len"] - 0.10)
        root = vsp_wing.section(half_width + 1.80)
        body_defaults = BodyCST(
            cabin_start_m=28.5, taper_start_m=x0 + length * stations[-2],
            tail_x_m=x0 + length, half_width_m=half_width,
            mid_z_m=bounds["Z_Min"] + half_height,
            upper_height_m=half_height, lower_height_m=half_height,
            full_section_x_m=x0 + length * stations[-3], entry_scale=0.90,
            tail_cap_radius_m=0.1, tail_cone_angle_deg=10., tail_cone_length_m=0.25,
        )
        root_chord = np.interp(root[1], np.asarray(vsp_wing.leading)[:, 1], vsp_wing.chords)
        junction_defaults = Junction(wing_root_x_m=root[0], wing_root_y_m=root[1],
                                     wing_root_z_m=root[2], body_start_m=28.65,
                                     body_end_m=float(root[0] + root_chord + 2.39),
                                     max_opening_deg=28., smooth_edges=True, wrap_forebody=True)
    elif profile != "legacy":
        raise ValueError(f"Unknown baseline profile {profile}")
    if tail_parameters is not None:
        tail_surfaces = tuple(TailSurface(**{**entry, "sections": tuple(TailFoil(**foil)
                                  for foil in entry["sections"])}) for entry in tail_parameters)
    if not isinstance(join_tail_roots, bool) or not isinstance(tail_placement, dict):
        raise ValueError("Expected a Boolean join_tail_roots and a tail_placement object")
    if tail_placement.keys() - {surface.name for surface in tail_surfaces}:
        raise ValueError("Tail placement references an unknown tail family")
    source_tail_surfaces = tail_surfaces
    placements = {surface.name: TailPlacement(**tail_placement.get(surface.name, {}))
                  for surface in source_tail_surfaces}
    tail_surfaces = tuple(placements[surface.name].apply(surface)
                          for surface in source_tail_surfaces)
    forebody_overrides = dict(parameters.pop("forebody", {}))
    legacy_geometry_keys = set(asdict(AIRFRAME_FOREBODY)) - {
        "vertical_envelope", "upper_crown_controls_m", "axial_offset_m"}
    if profile == "legacy" and legacy_geometry_keys <= forebody_overrides.keys():
        forebody_overrides.setdefault("upper_crown_controls_m", (0., 0., 0.))
    forebody = replace(forebody_defaults, **forebody_overrides, vertical_envelope=envelope)
    cargo = replace(vsp_cargo, clearance_m=parameters.pop("cargo_clearance_m", vsp_cargo.clearance_m))
    body = replace(body_defaults, **parameters.pop("fuselage", {}))
    junction_overrides = dict(parameters.pop("junction", {}))
    if replay_hash is not None and junction_overrides:
        junction_overrides.setdefault("smooth_edges", False)
        junction_overrides.setdefault("wrap_forebody", False)
    if junction_overrides.get("wrap_forebody", junction_defaults.wrap_forebody):
        junction_overrides.setdefault("body_start_m", forebody.leading_station + forebody.length
                                      + forebody.axial_offset_m)
    junction = replace(junction_defaults, **junction_overrides)
    airfoil = WingCST(**parameters.pop("wing_cst", {}))
    wing_overrides = parameters.pop("wing_planform", {})
    if vsp_wing is not None and wing_overrides:
        raise ValueError("The v4 baseline reads its wing planform directly from VSP")
    planform = WingPlanform(**wing_overrides)
    if parameters:
        raise ValueError(f"Unknown configuration keys: {', '.join(sorted(parameters))}")
    resolution = {"chordwise_points": 121, "fairing_spanwise_points": 65} if junction.wrap_forebody else {}
    model, vehicle = generate_airframe(forebody, cargo, body, junction, airfoil,
                                      wing_planform=planform, airfoil_directory=output,
                                      vsp_wing=vsp_wing, tail_surfaces=tail_surfaces,
                                      join_tail_roots=join_tail_roots, **resolution)
    config = asdict(forebody)
    config.pop("vertical_envelope")
    replay = {"forebody": config, "fuselage": asdict(body), "junction": asdict(junction),
              "wing_cst": asdict(airfoil),
              "wing_planform": {} if vsp_wing is not None else asdict(planform),
              "cargo_clearance_m": cargo.clearance_m}
    transition_roof = model.centerline_roof("forebody_transition")
    rise_angles = np.rad2deg(np.arctan2(np.diff(transition_roof[:, 1]), np.diff(transition_roof[:, 0])))
    receipt = {
        "vsp_baseline": str(vsp.resolve()), "vsp_sha256": source_hash,
        "geometry_hash": model.geometry_hash, "coordinate_convention": "X aft, Y right, Z up, meters",
        "mesh": {"vertices": len(model.vertices), "triangles": len(model.faces),
                 "closed_connected_oriented": True, "volume_m3": model.volume_m3,
                 "wetted_area_m2": model.wetted_area_m2,
                 "regions": np.unique(model.regions).tolist()},
        "cargo_envelope": asdict(cargo), "cargo_vertical_margin_m": model.cargo_vertical_margin_m,
        "cargo_lateral_margin_m": model.cargo_lateral_margin_m,
        "wing_root_le_m": model.wing_root_le_m, "forebody_tail_x_m": model.forebody_tail_x_m,
        "transition_roof_centerline": {
            "forebody_tail_z_m": float(transition_roof[0, 1]),
            "fuselage_entry_z_m": float(transition_roof[-1, 1]),
            "max_rise_angle_deg": float(rise_angles.max()),
        },
        "wing_root_setback_m": model.wing_root_le_m[0] - model.forebody_tail_x_m,
        "wing_reference_area_m2": float(vehicle.reference_area),
        "wing_reference_chord_m": float(vehicle.reference_chord),
        "wing_reference_span_m": float(vehicle.reference_span),
        "scope": "primary outer mold line: forebody, fuselage, junction and main wing",
    }
    if model.leading_guide_m is not None:
        receipt["leading_edge_guide_m"] = model.leading_guide_m.tolist()
    if tail_surfaces or tail_parameters is not None:
        replay["tail_surfaces"] = [asdict(surface) for surface in source_tail_surfaces]
    if tail_placement or join_tail_roots:
        replay["tail_placement"] = {name: asdict(placement) for name, placement in placements.items()}
    if join_tail_roots:
        replay["join_tail_roots"] = True
        receipt["tail_root_checks"] = model.tail_root_checks
    if tail_surfaces:
        if join_tail_roots:
            receipt["scope"] += "; exterior union with vertical tails and ventral fins"
            receipt["mesh"].update(component_shell_count=1, boolean_union=True)
        else:
            receipt["scope"] += "; individually closed vertical-tail and ventral-fin shells"
            receipt["mesh"].update(closed_connected_oriented=False, component_shell_count=1 + 2 * len(tail_surfaces),
                                   closed_oriented_per_shell=True, boolean_union=False,
                                   volume_and_wetted_area_scope="primary shell")
        receipt["tail_surfaces"] = {}
        for surface in tail_surfaces:
            mask = np.char.startswith(model.regions, surface.name + "_")
            vertices = model.vertices[np.unique(model.faces[mask])]
            reference = tail_refs.get(surface.name, {})
            receipt["tail_surfaces"][surface.name] = {
                "baseline": reference, "origin_m": list(surface.origin_m),
                "cant_deg": surface.cant_deg, "right_leading_edge_m": surface.leading_edges().tolist(),
                "chords_m": list(surface.chords_m), "span_stations_m": list(surface.span_m),
                "mesh_bbox_min_m": vertices.min(axis=0).tolist(),
                "mesh_bbox_size_m": np.ptp(vertices, axis=0).tolist(),
                "triangles_both_sides": int(mask.sum()),
                "root_and_tip_caps": "buried root trimmed by union, flat tip" if join_tail_roots else "flat",
            }
    if vsp_wing is not None:
        wing = vehicle.wings.main_wing
        actual_le = np.array([segment.origin[0] for segment in wing.segments.values()]) + wing.origin[0]
        actual_chords = np.array([segment.root_chord_percent for segment in wing.segments.values()]) * wing.chords.root
        expected_le = np.vstack((vsp_wing.section(junction.wing_root_y_m), vsp_wing.leading[1:]))
        expected_chords = np.interp(expected_le[:, 1], np.asarray(vsp_wing.leading)[:, 1], vsp_wing.chords)
        le_error = float(np.max(np.abs(actual_le - expected_le)))
        chord_error = float(np.max(np.abs(actual_chords - expected_chords)))
        if max(le_error, chord_error) > 1e-8:
            raise ValueError("Generated wing stations differ from the OpenVSP baseline")
        body_regions = ("forebody_lower", "forebody_upper", "forebody_transition", "fuselage")
        body_faces = model.faces[np.isin(model.regions, body_regions)]
        body_extent = np.ptp(model.vertices[np.unique(body_faces)], axis=0)
        replay.update(baseline_profile=profile, baseline_sha256=source_hash)
        receipt["vsp_v4_alignment"] = {
            "body_reference_bounds_m": bounds,
            "body_mesh_extent_m": body_extent.tolist(),
            "body_extent_delta_m": (body_extent - [bounds["X_Len"], bounds["Y_Len"],
                                                    bounds["Z_Len"]]).tolist(),
            "vsp_full_wing_le_m": vsp_wing.leading,
            "vsp_full_wing_chords_m": vsp_wing.chords,
            "generated_exposed_wing_le_m": actual_le.tolist(),
            "generated_exposed_wing_chords_m": actual_chords.tolist(),
            "max_le_coordinate_error_m": le_error,
            "max_chord_error_m": chord_error,
            "wing_outer_width_m": float(np.ptp(model.vertices[:, 1])),
            "comparison_reference": {"Sref_m2": vsp_wing.sref, "bref_m": vsp_wing.bref,
                                     "cref_m": vsp_wing.cref, "moment_origin_m": vsp_wing.moment_origin,
                                     "length_definition": "OpenVSP main_wing TotalChord"},
            "vspaero_stored_reference": vsp_wing.stored_reference,
        }
    _write_stl(output / "airframe.stl", model)
    np.savez_compressed(output / "airframe.npz", vertices=model.vertices, faces=model.faces,
                        regions=model.regions)
    _plot(output / "airframe.png", model, cargo)
    if tail_surfaces:
        _tail_plot(output / "tail_detail.png", model)
    for name, content in (("parameters.json", replay), ("geometry_checks.json", receipt)):
        (output / name).write_text(json.dumps(content, indent=2, allow_nan=False) + "\n",
                                   encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vsp-baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--parameters", type=Path, help="Override or replay the JSON geometry parameters")
    parser.add_argument("--join-tail-roots", action="store_true",
                        help="Include the v4 tail surfaces and join them to the airframe")
    args = parser.parse_args()
    try:
        params = json.loads(args.parameters.read_text(encoding="utf-8-sig")) if args.parameters else {}
        if not isinstance(params, dict):
            raise ValueError("Airframe parameters must be a JSON object")
        if args.join_tail_roots:
            params["join_tail_roots"] = True
        receipt = export_airframe(args.vsp_baseline, args.output, params)
    except (OSError, TypeError, ValueError, ElementTree.ParseError) as error:
        parser.error(str(error))
    shells = receipt["mesh"].get("component_shell_count", 1)
    print(f"{receipt['mesh']['triangles']} outer-surface triangles in {shells} closed shell(s); "
          f"wing-root setback {receipt['wing_root_setback_m']:.2f} m")


if __name__ == "__main__":
    main()
