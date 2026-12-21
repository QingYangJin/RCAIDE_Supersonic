"""Run the Issue #1 demonstrator with the project RCAIDE interpreter."""

import argparse
import csv
from dataclasses import asdict, replace
from hashlib import sha256
from importlib.metadata import version
import itertools
import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from .aero import analyze_forebody
from .geometry import (
    V3_FUSELAGE_WIDTH_M, GeometryConfig, VerticalEnvelope, fuselage_transition, generate_forebody,
)
from .wing import (
    V3_FOLD_STATION_M, Flow, Reference, analyze_wing, build_v3_equivalent_wing, grid_converged,
    run_thin_wing_benchmark, wing_polygons, wing_surface_grid,
)
from .wing_cst import WingCST, chord_stations


_CONTACT_TOL_M = 1e-8
_V3_VERTICAL_ENVELOPE = VerticalEnvelope(-3.25, 3.25, -0.5)
_V3_BASELINE_SHA256 = "608e0b4c00327085227f52284a4f90ec055f1d90641aa905186b5b0ef6a64956"
_BASELINE_SHOCK_ANGLE_DEG = 20.0


def _read_vertical_reference(path):
    if path is None:
        return _V3_VERTICAL_ENVELOPE, _V3_BASELINE_SHA256
    data = path.read_bytes()
    root = ElementTree.fromstring(data)

    def parameter(component, field):
        match = root.findall(f"./Vehicle/Geom/ParmContainer[Name='{component}']/{field}")
        if len(match) != 1 or "Value" not in match[0].attrib:
            raise ValueError(f"Expected one {component} {field} in the VSP model")
        return float(match[0].attrib["Value"])

    z_min = parameter("fuselage_2", "BBox/Z_Min")
    z_max = z_min + parameter("fuselage_2", "BBox/Z_Len")
    contact = parameter("main_wing", "XForm/Z_Location")
    return VerticalEnvelope(z_min, z_max, contact), sha256(data).hexdigest()


def _forebody_height(mesh):
    center = len(mesh.leading_edge) // 2
    z = mesh.vertices[:, 2]
    return {
        "forebody_z_bounds_m": [float(z.min()), float(z.max())],
        "centerline_descent_m": float(mesh.leading_edge[center, 2] - mesh.tail_section[0, center, 2]),
    }


def _attached_wing(mesh, channel_width_m=V3_FUSELAGE_WIDTH_M, *,
                   wing_cst=WingCST(), airfoil_directory=None):
    if not np.isfinite(channel_width_m) or not (
            V3_FUSELAGE_WIDTH_M <= channel_width_m < 2 * V3_FOLD_STATION_M):
        raise ValueError("channel width must fit the v3 fuselage and remain inside both sweep breaks")
    half_width = channel_width_m / 2
    contacts = mesh.side_edges[:, -1]
    right = contacts[1]
    if not np.allclose(contacts[:, 1], [-half_width, half_width], rtol=0, atol=_CONTACT_TOL_M):
        raise ValueError("forebody tail width must match the fuselage channel width")
    if not np.allclose(contacts[0], right * [1, -1, 1], rtol=0, atol=_CONTACT_TOL_M):
        raise ValueError("the two forebody contacts must be mirrored")
    # The forebody and wings are on opposite sides of the tail X plane.
    # On that plane their Y ranges meet only at the two outer corners.
    x, y = mesh.vertices[:, :2].T
    if (np.any(x > right[0] + _CONTACT_TOL_M)
            or np.any(np.abs(y) > half_width + _CONTACT_TOL_M)):
        raise ValueError("forebody must remain within the tail station and channel bounds")
    outer = mesh.vertices[np.abs(y) >= half_width - _CONTACT_TOL_M]
    if np.any(np.linalg.norm(outer - contacts[(outer[:, 1] > 0).astype(int)], axis=1)
              > _CONTACT_TOL_M):
        raise ValueError("the forebody must reach the channel boundary only at the tail corners")
    vehicle = build_v3_equivalent_wing(tuple(float(value) for value in right), wing_cst,
                                       airfoil_directory=airfoil_directory)
    polygons = wing_polygons(vehicle)
    y = polygons[:, :, 1]
    if not np.isfinite(polygons).all() or not np.all(
            (y.min(axis=1) >= half_width - _CONTACT_TOL_M)
            | (y.max(axis=1) <= -half_width + _CONTACT_TOL_M)):
        raise ValueError("wing panels must remain outside the fuselage channel")
    points = polygons.reshape(-1, 3)
    if np.any(points[:, 0] < right[0] - _CONTACT_TOL_M):
        raise ValueError("wing panels must stay aft of the forebody tail")
    for contact in contacts:
        forward = points[(np.sign(points[:, 1]) == np.sign(contact[1]))
                         & (points[:, 0] <= contact[0] + _CONTACT_TOL_M)]
        if not len(forward) or np.any(np.linalg.norm(forward - contact, axis=1) > _CONTACT_TOL_M):
            raise ValueError("each wing can reach the forebody tail only at its root leading edge")
    return vehicle, polygons, contacts


def _plot(mesh, wing_surfaces, wing, contacts, transition, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection
    from matplotlib.patches import Patch
    from matplotlib.ticker import MaxNLocator
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    fig = plt.figure(figsize=(15, 5.4), layout="constrained")
    view = fig.add_subplot(131, projection="3d")
    plan = fig.add_subplot(132)
    detail = fig.add_subplot(133)
    colors = {"upper": "#318479", "lower": "#005a75", "base": "#925f46"}
    view.add_collection3d(Poly3DCollection(
        mesh.vertices[mesh.faces], facecolors=[colors[r] for r in mesh.regions],
        edgecolors="none"))
    for half in wing_surfaces:
        for skin, color in zip(half, ("#d08023", "#965719")):
            view.plot_surface(*np.moveaxis(skin, -1, 0), color=color, shade=True,
                              rstride=1, cstride=1)
    for surface in np.moveaxis(transition, 1, 0):
        view.plot_surface(*np.moveaxis(surface, -1, 0), color="#87919a", shade=True)
    points = np.vstack([mesh.vertices, wing_surfaces.reshape(-1, 3), transition.reshape(-1, 3)])
    bounds = [(float(axis.min()), float(axis.max())) for axis in points.T]
    view.set(xlim=bounds[0], ylim=bounds[1], zlim=bounds[2],
             xlabel="X aft (m)", ylabel="Y (m)", zlabel="Z up (m)",
             title="Forebody and double-delta wing")
    view.set_box_aspect(np.ptp(points, axis=0))
    view.xaxis.labelpad = 9
    for axis in (view.xaxis, view.yaxis):
        axis.set_major_locator(MaxNLocator(4))
    view.zaxis.set_major_locator(MaxNLocator(2))
    view.view_init(elev=24, azim=-126)
    view.legend(handles=[Patch(color=colors["upper"], label="Forebody"),
                         Patch(color="#87919a", label="Fuselage transition"),
                         Patch(color="#d08023", label="CST wing skins")], loc="upper left")
    outline = np.vstack((transition[:, 0, 0, :2], transition[::-1, 0, -1, :2]))
    wing_outlines = [np.vstack((skin[:, 0, :2], skin[::-1, -1, :2]))
                     for skin in wing_surfaces[:, 0]]
    for ax in (plan, detail):
        ax.add_collection(PolyCollection(mesh.vertices[mesh.faces, :2],
                                         facecolors=colors["upper"], edgecolors="face"))
        ax.add_collection(PolyCollection(wing_outlines, facecolors="#d08023",
                                         edgecolors="#874f13", linewidths=0.6))
        for edge in mesh.side_edges:
            ax.plot(*edge[:, :2].T, color="#194c44", linewidth=0.8)
        ax.add_collection(PolyCollection([outline], facecolors="#d0d6db",
                                         edgecolors="#525c66", linewidths=0.9,
                                         linestyles="--", hatch="//"))
        ax.axhline(0, linestyle=":", color="#575757", linewidth=0.8)
        ax.scatter(*contacts[:, :2].T, color="#b7393d", edgecolor="white", s=38, zorder=4,
                   label="3D root contacts")
        ax.set_aspect("equal")
    plan.set(xlim=(bounds[0][0] - 2, bounds[0][1] + 2),
             ylim=(bounds[1][0] - 2, bounds[1][1] + 2),
             xlabel="X aft (m)", ylabel="Y (m)", title="Planform with open center")
    fold_x, fold_y, _ = np.asarray(wing.origin[0]) + wing.segments.fold.origin[0]
    plan.scatter([fold_x, fold_x], [-fold_y, fold_y], marker="o",
                 facecolors="white", edgecolors="#333333", s=24, zorder=3, label="Sweep break")
    plan.legend(loc="upper left", fontsize=8)
    root_x, root_y = contacts[1, :2]
    detail.set(xlim=(root_x - 5, root_x + 14), ylim=(-fold_y - 2, fold_y + 2),
               xlabel="X aft (m)", ylabel="Y (m)", title="Forebody tail and root contacts")
    detail.annotate("", (root_x, root_y), (root_x, -root_y),
                    arrowprops={"arrowstyle": "<->", "color": "#333333"})
    detail.text(root_x + 0.4, 0, f"{2 * root_y:.2f} m", va="bottom", fontsize=9,
                bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.9})
    fig.savefig(path, dpi=170)
    plt.close(fig)


def _plot_height(mesh, previous, transition, contacts, envelope, path):
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(10, 5.5), layout="constrained")
    for sample, label, color, style in (
        (previous, "Previous forebody (30 deg)", "#a04463", "--"),
        (mesh, "Height-constrained forebody", "#004488", "-"),
    ):
        x, index = np.unique(sample.vertices[:, 0], return_inverse=True)
        z_min = np.full(len(x), np.inf)
        z_max = np.full(len(x), -np.inf)
        np.minimum.at(z_min, index, sample.vertices[:, 2])
        np.maximum.at(z_max, index, sample.vertices[:, 2])
        ax.plot(x, z_min, color=color, linestyle=style, label=label)
        ax.plot(x, z_max, color=color, linestyle=style)
    x = transition[:, 0, 0, 0]
    ax.plot(x, transition[..., 2].min(axis=(1, 2)), ":", color="#293d32",
            linewidth=2, label="Local fuselage transition")
    ax.plot(x, transition[..., 2].max(axis=(1, 2)), ":", color="#293d32", linewidth=2)
    ax.axhspan(envelope.z_min_m, envelope.z_max_m, color="#d2e0e9", alpha=0.45, zorder=-1)
    ax.axhline(envelope.z_min_m, color="#59616b", linestyle="-.", label="VSP fuselage Z limits")
    ax.axhline(envelope.z_max_m, color="#59616b", linestyle="-.")
    ax.scatter(contacts[1, 0], contacts[1, 2], marker="D", s=33, color="#963700",
               label="Wing root leading edge (side projection)", zorder=4)
    ax.set(xlabel="X aft (m)", ylabel="Z up (m)", title="Ma25 forebody vertical envelope")
    ax.set_aspect("equal", adjustable="box")
    ax.legend(loc="lower left", fontsize=8)
    fig.savefig(path, dpi=170, facecolor="white")
    plt.close(fig)


def _plot_wing_section(section, path):
    import matplotlib.pyplot as plt

    x = chord_stations(201)
    upper, lower = section.ordinates(x)
    fig, ax = plt.subplots(figsize=(9, 2.4), layout="constrained")
    ax.plot(x, upper, color="#965719", label="Upper skin")
    ax.plot(x, lower, color="#005a75", linestyle="--", label="Lower skin")
    ax.plot(x, (upper + lower) / 2, color="#515151", linestyle=":", label="Mean camber line")
    ax.set(xlabel="x / c", ylabel="z / c", title="Shared fifth-order CST wing section")
    ax.set_aspect("equal", adjustable="datalim")
    ax.legend(loc="upper right", ncols=3, fontsize=8)
    fig.savefig(path, dpi=170, facecolor="white")
    plt.close(fig)


def run(output: Path, channel_width_m=V3_FUSELAGE_WIDTH_M, *,
        vsp_baseline: Path | None = None, shock_angle_deg=_BASELINE_SHOCK_ANGLE_DEG,
        wing_cst: WingCST = WingCST()):
    envelope, source_hash = _read_vertical_reference(vsp_baseline)
    config = GeometryConfig(tail_width_m=channel_width_m, shock_angle_deg=shock_angle_deg,
                            vertical_envelope=envelope)
    mesh = generate_forebody(config)
    previous = generate_forebody(replace(config, shock_angle_deg=30.0, vertical_envelope=None))
    fine = generate_forebody(replace(config, spanwise_points=61, streamwise_points=81))
    finest = generate_forebody(replace(config, spanwise_points=121, streamwise_points=161))
    leading_edge_check = generate_forebody(replace(config, spanwise_points=121,
                                                   streamwise_points=321))
    pressure_grids = {"coarse": mesh, "fine": fine, "finest": finest,
                      "leading_edge_check": leading_edge_check}
    changed = generate_forebody(replace(config, thickness=1.3 * config.thickness))
    vehicle, polygons, contacts = _attached_wing(
        mesh, channel_width_m, wing_cst=wing_cst, airfoil_directory=output)
    transitions = {label: fuselage_transition(grid) for label, grid in pressure_grids.items()}
    transition = transitions["coarse"]
    output.mkdir(parents=True, exist_ok=True)
    native_wing = vehicle.wings.main_wing
    wing_surfaces = wing_surface_grid(native_wing)
    assembly_hash = sha256(bytes.fromhex(mesh.geometry_hash)
                           + polygons.astype("<f8").tobytes()
                           + wing_surfaces.astype("<f8").tobytes()).hexdigest()
    reference = Reference(float(vehicle.reference_area), float(vehicle.reference_chord),
                          (12.0, 0.0, 0.0))
    flows = [Flow(mach, alpha) for mach, alpha in itertools.product(
        (2.0, 3.0, 4.0, 5.0), (1.0, 2.0, 4.0))]
    rows, diagnostics = [], []
    for flow in flows:
        pressure_results = {label: analyze_forebody(grid, flow, reference)
                            for label, grid in pressure_grids.items()}
        forebody = pressure_results["coarse"]
        wing = analyze_wing(vehicle, flow, reference)
        components = ("cl", "cd", "cm")
        grid_results = list(pressure_results.items())
        checks = {
            f"{first_label}_to_{second_label}": {
                key: (grid_converged(getattr(first, key), getattr(second, key))
                      if getattr(first, key) is not None and getattr(second, key) is not None
                      else None)
                for key in components
            }
            for (first_label, first), (second_label, second) in zip(grid_results, grid_results[1:])
        }
        pressure_pass = all(value is True for pair in checks.values() for value in pair.values())
        forebody_status, forebody_reason = forebody.status, forebody.reason
        if forebody.status == "MODELED_PRESSURE_ONLY" and not pressure_pass:
            forebody_status = "UNVALIDATED_FOREBODY_REFINEMENT"
            forebody_reason = "Adjacent meshes failed the coefficient or attached-shock gate"
        forebody_coefficients = {key: getattr(forebody, key) if pressure_pass else None
                                 for key in components}
        # An unqualified or incomplete wing never contributes accepted coefficients.
        complete = pressure_pass and all(getattr(wing, key) is not None for key in components)
        combined = {key: (getattr(forebody, key) + getattr(wing, key) if complete else None)
                    for key in components}
        rows.append({
            "mach_analysis": flow.mach, "alpha_deg": flow.alpha_deg, "beta_deg": 0.0,
            "temperature_k": flow.temperature_k, "density_kg_m3": flow.density_kg_m3,
            "sound_speed_m_s": flow.sound_speed_m_s, "speed_m_s": flow.speed_m_s,
            "q_pa": flow.q_pa, "mach_design": config.M_design,
            "forebody_geometry_hash": mesh.geometry_hash, "geometry_hash": assembly_hash,
            "forebody_method": "tangent-wedge shock-expansion (upper/lower pressure only)",
            "forebody_status": forebody_status, "forebody_reason": forebody_reason,
            "forebody_cl": forebody_coefficients["cl"],
            "forebody_cd_modeled": forebody_coefficients["cd"],
            "forebody_cm": forebody_coefficients["cm"],
            "forebody_ld_modeled": (forebody.cl / forebody.cd
                                    if pressure_pass and forebody.cd > 0 else None),
            "forebody_refinement_pass": pressure_pass,
            "wing_method": wing.method, "wing_branch_executed": wing.branch,
            "wing_leading_edge_normal_mach": wing.leading_edge_normal_mach,
            "wing_status": wing.status, "wing_reason": wing.reason,
            "wing_cl": wing.cl, "wing_cd_modeled": wing.cd, "wing_cm": wing.cm,
            "combined_status": "MODELED_COMPONENTS_ONLY" if complete else "NOT_AVAILABLE",
            "combined_cl": combined["cl"], "combined_cd_modeled": combined["cd"],
            "combined_cm": combined["cm"],
            "combined_ld_modeled": (combined["cl"] / combined["cd"]
                                    if complete and combined["cd"] > 0 else None),
        })
        diagnostics.append({"flow": asdict(flow), "wing_solver_diagnostics": wing.receipts,
                            "forebody_force_n": forebody.force_n,
                            "forebody_moment_nm": forebody.moment_nm,
                            "forebody_fine": {key: getattr(pressure_results["fine"], key)
                                              for key in components},
                            "forebody_pressure_by_grid": {label: asdict(result)
                                                          for label, result in pressure_results.items()},
                            "forebody_refinement_checks": checks})
    with (output / "supersonic_scan.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    subsonic = Flow(0.3, 2.0)
    subsonic_wing = analyze_wing(vehicle, subsonic, reference)
    compatibility = {}
    for label, flow in (("subsonic", subsonic), ("transonic", Flow(1.0, 2.0)),
                        ("supersonic", Flow(3.5, 2.0))):
        result = subsonic_wing if label == "subsonic" else analyze_wing(vehicle, flow, reference)
        compatibility[label] = {"flow": asdict(flow), "speed_m_s": flow.speed_m_s,
                                "q_pa": flow.q_pa, "result": asdict(result)}
    receipt = {
        "status": "PARTIAL",
        "rcaide_leads_version": version("RCAIDE-LEADS"),
        "reference": asdict(reference),
        "coordinates": "X aft, Y starboard, Z up; positive Cm nose-up",
        "geometry_config": asdict(config),
        "geometry_hash": assembly_hash,
        "vertical_envelope": {
            "vsp_source": str(vsp_baseline) if vsp_baseline else "Ma35v3.vsp3 (recorded reference)",
            "vsp_sha256": source_hash,
            "fuselage_component": "fuselage_2",
            "wing_height_source": "main_wing/XForm/Z_Location",
            **asdict(envelope),
            "previous_forebody": _forebody_height(previous),
            "by_grid": {
                label: {
                    **_forebody_height(grid),
                    "transition_z_bounds_m": [float(transitions[label][..., 2].min()),
                                              float(transitions[label][..., 2].max())],
                }
                for label, grid in pressure_grids.items()
            },
        },
        "wing_baseline": {
            "source": "Ma35v3.vsp3/main_wing planform; center strip removed",
            "root_leading_edge_contacts_m": contacts.tolist(),
            "fuselage_channel_width_m": channel_width_m,
            "projected_tip_to_tip_span_m": vehicle.reference_span,
            "exposed_projected_span_m": native_wing.spans.projected,
            "exposed_area_m2": native_wing.areas.reference,
            "exposed_mean_aerodynamic_chord_m": native_wing.chords.mean_aerodynamic,
            "half_span_stations_m": [contacts[1, 1]
                                     + native_wing.spans.projected * segment.percent_span_location / 2
                                     for segment in native_wing.segments.values()],
            "leading_edge_sweeps_deg": [float(np.rad2deg(segment.sweeps.leading_edge))
                                       for segment in list(native_wing.segments.values())[:-1]],
            "chord_stations_m": [native_wing.chords.root * segment.root_chord_percent
                                 for segment in native_wing.segments.values()],
            "forebody_aft_x_m": float(mesh.vertices[:, 0].max()),
            "forebody_contact_check": "point contact at the two aft outer corners; zero planform overlap area",
            "cst": {
                **asdict(wing_cst),
                "class_exponents": [0.5, 1.0],
                "bernstein_order": 5,
                "spanwise_distribution": "one normalized section scaled by local chord",
                "coordinate_file": Path(native_wing.segments.root.airfoil.coordinate_file).name,
                "native_segment_thickness_to_chord": {
                    segment.tag: float(segment.thickness_to_chord)
                    for segment in native_wing.segments.values()
                },
                "surface_grid_axes": ["right/left", "upper/lower", "span", "chord", "xyz"],
            },
        },
        "forebody_tail_width_m": float(np.ptp(mesh.tail_section[0, :, 1])),
        "effective_forebody_half_arc_deg": mesh.half_arc_deg,
        "fuselage_transition": {
            "length_m": float(transition[-1, 0, 0, 0] - transition[0, 0, 0, 0]),
            "max_sampled_section_width_m": float(np.ptp(transition[:, 0, :, 1], axis=1).max()),
            "end_section_width_m": float(np.ptp(transition[-1, 0, :, 1])),
            "geometry": "local afterbody loft with C1 continuity at the forebody tail",
            "included_in_pressure_model": False,
        },
        "forebody_closed_surface_area_m2_including_base": mesh.wetted_area,
        "forebody_volume_m3": mesh.volume,
        "changed_forebody_hash": changed.geometry_hash,
        "refined_forebody_hash": fine.geometry_hash,
        "forebody_refinement_meshes": {label: grid.geometry_hash
                                       for label, grid in pressure_grids.items()},
        "subsonic_wing_only": {"flow": asdict(subsonic), "speed_m_s": subsonic.speed_m_s,
                              "q_pa": subsonic.q_pa, "result": asdict(subsonic_wing)},
        "cst_wing_solver_compatibility": compatibility,
        "independent_thin_wing_lift_benchmark": run_thin_wing_benchmark(),
        "supersonic_diagnostics_not_for_combination": diagnostics,
    }
    (output / "diagnostics.json").write_text(
        json.dumps(receipt, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    np.savez_compressed(output / "geometry.npz", vertices=mesh.vertices, faces=mesh.faces,
                        regions=mesh.regions, normals=mesh.normals, areas=mesh.areas,
                        centroids=mesh.centroids, leading_edge=mesh.leading_edge,
                        forebody_side_edges=mesh.side_edges, wing_root_contacts=contacts,
                        forebody_tail_section=mesh.tail_section, forebody_tail_tangents=mesh.tail_tangents,
                        fuselage_transition=transition,
                        wing_cst_surfaces=wing_surfaces, wing_polygons=polygons)
    (output / "wing_cst.json").write_text(
        json.dumps(asdict(wing_cst), indent=2, allow_nan=False) + "\n", encoding="utf-8")
    _plot(mesh, wing_surfaces, native_wing, contacts, transition, output / "geometry.png")
    _plot_height(mesh, previous, transition, contacts, envelope, output / "height_profile.png")
    _plot_wing_section(wing_cst, output / "wing_section.png")
    return receipt, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Directory for generated results")
    parser.add_argument("--channel-width-m", type=float, default=V3_FUSELAGE_WIDTH_M,
                        help="Matched forebody tail and wing channel width (default: %(default)s m)")
    parser.add_argument("--vsp-baseline", type=Path,
                        help="Read the fuselage bounding box and wing height from this VSP file")
    parser.add_argument("--shock-angle-deg", type=float, default=_BASELINE_SHOCK_ANGLE_DEG,
                        help="Generating shock half-angle (default: %(default)s deg)")
    parser.add_argument("--wing-cst", type=Path,
                        help="JSON with upper/lower Bernstein weights and trailing_edge_gap")
    args = parser.parse_args()
    try:
        wing_cst = (WingCST(**json.loads(args.wing_cst.read_text(encoding="utf-8-sig")))
                    if args.wing_cst else WingCST())
        receipt, rows = run(args.output, args.channel_width_m, vsp_baseline=args.vsp_baseline,
                            shock_angle_deg=args.shock_angle_deg, wing_cst=wing_cst)
    except (TypeError, ValueError, OSError, ElementTree.ParseError) as exc:
        parser.error(str(exc))
    print(f"{receipt['status']}: {len(rows)} supersonic cases; "
          f"{sum(r['combined_cl'] is not None for r in rows)} accepted combinations.")


if __name__ == "__main__":
    main()
