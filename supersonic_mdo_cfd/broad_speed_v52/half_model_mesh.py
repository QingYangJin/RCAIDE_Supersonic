"""Boolean-unioned watertight v5.2 half-model (Y >= 0) generator & Gmsh isotropic volume mesher.

Workflow:
1. Build closed 2-manifold primary airframe + V-tail + enlarged ventral fins using sharp TE
   (te_gap=0.0 for Euler inviscid CFD; CAD/RANS preserves te_gap=0.001).
2. Perform exact manifold3d boolean union, mild sliver cleanup (.simplify), and exact Y >= 0
   symmetry-plane clipping (max symmetry boundary |Y| = 0.0 m).
3. Invoke Gmsh CLI with ClassifySurfaces + CreateGeometry + CombinedBoundary symmetry loop +
   radial Distance/Threshold field + Netgen 3D optimization to export fluid.su2.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np
from manifold3d import Error, Manifold, Mesh64, OpType

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from broad_speed_v52 import airframe_v52 as gen
else:
    from . import airframe_v52 as gen


def resolve_gmsh_executable(explicit: str | None = None) -> Path:
    """Find Gmsh CLI from CLI flag, GMSH_EXE env var, or system PATH."""
    candidates = [
        explicit,
        os.environ.get("GMSH_EXE"),
        shutil.which("gmsh"),
        shutil.which("gmsh.exe"),
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return Path(cand)
    raise FileNotFoundError(
        "Gmsh executable not found. Pass --gmsh <path>, set GMSH_EXE, or add gmsh to PATH."
    )


def make_manifold(vertices: np.ndarray, faces: np.ndarray, label: str) -> Manifold:
    mesh = Mesh64(
        np.ascontiguousarray(vertices, dtype=np.float64),
        np.ascontiguousarray(faces, dtype=np.uint64),
    )
    m = Manifold(mesh)
    if m.status() != Error.NoError or m.is_empty():
        raise RuntimeError(f"Failed to create closed Manifold for '{label}': {m.status()}")
    return m


def make_box_manifold(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> Manifold:
    pts = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float64)
    tris = np.array([
        [0, 2, 1], [0, 3, 2],
        [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4],
        [2, 3, 7], [2, 7, 6],
        [0, 4, 7], [0, 7, 3],
        [1, 2, 6], [1, 6, 5],
    ], dtype=np.uint64)
    return make_manifold(pts, tris, "clip_box")


def build_watertight_half_stl(
    out_dir: Path,
    design: gen.Design18D | None = None,
    n_chord: int = 55,
    n_body_y: int = 21,
    te_gap: float = 0.0,
    simplify_tol_m: float = 0.008,
) -> tuple[Path, dict]:
    """Boolean-union v5.2 primary airframe + V-tail + ventral fins, clip cleanly to Y >= 0."""
    t0 = time.time()
    out_dir.mkdir(parents=True, exist_ok=True)
    d = design if design is not None else gen.Design18D()
    v_all, f_all, r_all, _, _, _, rep = gen.build_redesigned_airframe(
        d, n_chord=n_chord, n_body_y=n_body_y, te_gap=te_gap
    )

    tail_tags = ("vertical_tail_right", "vertical_tail_left", "ventral_fin_right", "ventral_fin_left")
    is_tail = np.isin(r_all, tail_tags)

    def extract_submesh(mask):
        sub_f = f_all[mask]
        used, inv = np.unique(sub_f, return_inverse=True)
        return v_all[used], inv.reshape(-1, 3)

    v_prim, f_prim = extract_submesh(~is_tail)
    body = make_manifold(v_prim, f_prim, "primary_airframe")
    parts = [body]
    overlaps = {}
    for tag in tail_tags:
        vt, ft = extract_submesh(r_all == tag)
        tm = make_manifold(vt, ft, tag)
        ov = float((body ^ tm).volume())
        if ov <= 0.0:
            raise RuntimeError(f"Appendage '{tag}' does not intersect primary airframe (overlap={ov})")
        overlaps[tag] = ov
        parts.append(tm)

    full = Manifold.batch_boolean(parts, OpType.Add)
    if simplify_tol_m > 0.0:
        full = full.simplify(simplify_tol_m)
    if full.status() != Error.NoError or len(full.decompose()) != 1 or full.genus() != 0:
        raise RuntimeError(
            f"Full union failed: status={full.status()}, comps={len(full.decompose())}, genus={full.genus()}"
        )

    clip_box = make_box_manifold(-10.0, 120.0, 0.0, 70.0, -25.0, 25.0)
    half = full ^ clip_box
    if half.status() != Error.NoError or len(half.decompose()) != 1 or half.genus() != 0:
        raise RuntimeError(
            f"Half cut failed: status={half.status()}, comps={len(half.decompose())}, genus={half.genus()}"
        )

    half_m = half.to_mesh64()
    hv = np.array(half_m.vert_properties[:, :3], dtype=np.float64, copy=True)
    hf = np.array(half_m.tri_verts, dtype=np.int64, copy=True)
    hv[np.abs(hv[:, 1]) < 1e-7, 1] = 0.0

    tri_y = hv[hf, 1]
    on_sym = np.all(tri_y <= 1e-7, axis=1)
    ext_f = hf[~on_sym]
    used_ext, inv_ext = np.unique(ext_f, return_inverse=True)
    ext_v = hv[used_ext]
    ext_f = inv_ext.reshape(-1, 3)

    edges = np.sort(ext_f[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    u_edges, counts = np.unique(edges, axis=0, return_counts=True)
    bnd_edges = u_edges[counts == 1]
    nonman = int(np.sum(counts > 2))
    max_bnd_y = float(np.max(np.abs(ext_v[bnd_edges, 1]))) if len(bnd_edges) else -1.0
    if nonman != 0 or max_bnd_y > 1e-6 or len(bnd_edges) == 0:
        raise RuntimeError(
            f"Invalid half-skin boundary: nonman={nonman}, n_bnd={len(bnd_edges)}, max_bnd_y={max_bnd_y}"
        )

    full_m = full.to_mesh64()
    gen.write_binary_stl(
        out_dir / "v52_full_unioned.stl",
        np.asarray(full_m.vert_properties[:, :3]),
        np.asarray(full_m.tri_verts, dtype=np.int64),
    )
    half_skin_stl = out_dir / "v52_half_skin.stl"
    gen.write_binary_stl(half_skin_stl, ext_v, ext_f)

    info = dict(
        geometry_hash=rep["geometry_hash"],
        l0_all_passed=rep["l0_continuity_checks"]["all_passed"],
        full_volume_m3=float(full.volume()),
        full_surface_area_m2=float(full.surface_area()),
        half_volume_m3=float(half.volume()),
        half_skin_vertices=int(len(ext_v)),
        half_skin_triangles=int(len(ext_f)),
        sym_boundary_edges=int(len(bnd_edges)),
        max_sym_boundary_y_m=max_bnd_y,
        tail_overlaps_m3=overlaps,
        elapsed_s=round(time.time() - t0, 2),
    )
    return half_skin_stl, info


def verify_su2_mesh(su2_path: Path) -> dict:
    """Parse fluid.su2 to verify positive tetrahedron volumes, markers, and wetted area."""
    lines = su2_path.read_text(encoding="ascii", errors="replace").splitlines()
    tets: list[list[int]] = []
    pts: list[list[float]] = []
    markers: dict[str, np.ndarray] = {}
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("NELEM="):
            nelem = int(line.split("=")[1])
            for k in range(1, nelem + 1):
                parts = lines[i + k].split()
                if parts[0] == "10":
                    tets.append([int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4])])
            i += nelem + 1
        elif line.startswith("NPOIN="):
            npoin = int(line.split("=")[1].split()[0])
            for k in range(1, npoin + 1):
                parts = lines[i + k].split()
                pts.append([float(parts[0]), float(parts[1]), float(parts[2])])
            i += npoin + 1
        elif line.startswith("MARKER_TAG="):
            tag = line.split("=")[1].strip()
            melem = int(lines[i + 1].split("=")[1])
            tris = []
            for k in range(2, melem + 2):
                parts = lines[i + k].split()
                if parts[0] == "5":
                    tris.append([int(parts[1]), int(parts[2]), int(parts[3])])
            markers[tag] = np.asarray(tris, dtype=np.int64)
            i += melem + 2
        else:
            i += 1

    pts_arr = np.asarray(pts, dtype=np.float64)
    tets_arr = np.asarray(tets, dtype=np.int64)
    v0, v1, v2, v3 = pts_arr[tets_arr[:, 0]], pts_arr[tets_arr[:, 1]], pts_arr[tets_arr[:, 2]], pts_arr[tets_arr[:, 3]]
    vols = np.einsum("ij,ij->i", v1 - v0, np.cross(v2 - v0, v3 - v0)) / 6.0
    min_abs_vol = float(np.min(np.abs(vols)))
    zero_vol = int(np.sum(np.abs(vols) <= 1e-12))
    pos_frac = float(np.mean(vols > 0))
    neg_frac = float(np.mean(vols < 0))
    mixed_sign = pos_frac > 0.0 and neg_frac > 0.0

    af_tris = markers.get("airframe", np.zeros((0, 3), dtype=np.int64))
    if len(af_tris):
        av = pts_arr[af_tris]
        af_area = float(0.5 * np.linalg.norm(np.cross(av[:, 1] - av[:, 0], av[:, 2] - av[:, 0]), axis=1).sum())
    else:
        af_area = 0.0

    return dict(
        nodes=int(len(pts_arr)),
        volume_tets=int(len(tets_arr)),
        markers={k: int(len(v)) for k, v in markers.items()},
        airframe_half_area_m2=af_area,
        min_abs_tet_vol_m3=min_abs_vol,
        zero_vol_tets=zero_vol,
        pos_vol_frac=pos_frac,
        mixed_sign=mixed_sign,
    )


def mesh_half_domain_gmsh(
    half_skin_stl: Path,
    out_dir: Path,
    gmsh_exe: Path | None = None,
    lc_airframe: float = 0.60,
    lc_far: float = 45.0,
    threads: int = 8,
    classify_angle_deg: float = 35.0,
    alg_2d: int = 6,
    alg_3d: int = 10,
    angle_tol_facet_overlap: float | None = None,
    timeout_s: int = 90,
) -> tuple[Path, dict]:
    """Run Gmsh CLI with isotropic surface remeshing on sharp-TE half-skin + Netgen 3D optimization."""
    t0 = time.time()
    gmsh_path = gmsh_exe if gmsh_exe is not None else resolve_gmsh_executable()
    atol_line = (
        f"Mesh.AngleToleranceFacetOverlap = {angle_tol_facet_overlap:g};\n"
        if angle_tol_facet_overlap is not None
        else ""
    )
    geo_text = f"""
General.NumThreads = {threads};
Merge "{half_skin_stl.name}";

// Classify sharp feature edges (LE, TE, wingtip, tail-body seams, symmetry boundary)
ClassifySurfaces{{{classify_angle_deg:g} * Pi / 180, 1, 1, 180 * Pi / 180}};
CreateGeometry;

af_surfs() = Surface{{:}};
sym_curves() = CombinedBoundary{{ Surface{{af_surfs()}}; }};
Printf("AIRFRAME_SURFS=%g  SYM_CURVES=%g", #af_surfs(), #sym_curves());

lc_far = {lc_far};
p1 = newp; Point(p1) = {{-160,   0, -180, lc_far}};
p2 = newp; Point(p2) = {{ 320,   0, -180, lc_far}};
p3 = newp; Point(p3) = {{ 320,   0,  180, lc_far}};
p4 = newp; Point(p4) = {{-160,   0,  180, lc_far}};
p5 = newp; Point(p5) = {{-160, 200, -180, lc_far}};
p6 = newp; Point(p6) = {{ 320, 200, -180, lc_far}};
p7 = newp; Point(p7) = {{ 320, 200,  180, lc_far}};
p8 = newp; Point(p8) = {{-160, 200,  180, lc_far}};

l1 = newl; Line(l1) = {{p1, p2}};
l2 = newl; Line(l2) = {{p2, p3}};
l3 = newl; Line(l3) = {{p3, p4}};
l4 = newl; Line(l4) = {{p4, p1}};
l5 = newl; Line(l5) = {{p5, p6}};
l6 = newl; Line(l6) = {{p6, p7}};
l7 = newl; Line(l7) = {{p7, p8}};
l8 = newl; Line(l8) = {{p8, p5}};
l9 = newl; Line(l9) = {{p1, p5}};
l10 = newl; Line(l10) = {{p2, p6}};
l11 = newl; Line(l11) = {{p3, p7}};
l12 = newl; Line(l12) = {{p4, p8}};

ll_sym_far = newll; Curve Loop(ll_sym_far) = {{l1, l2, l3, l4}};
ll_sym_body = newll; Curve Loop(ll_sym_body) = {{sym_curves()}};
s_sym = news; Plane Surface(s_sym) = {{ll_sym_far, ll_sym_body}};

ll_f1 = newll; Curve Loop(ll_f1) = {{l5, l6, l7, l8}};     s_f1 = news; Plane Surface(s_f1) = {{ll_f1}};
ll_f2 = newll; Curve Loop(ll_f2) = {{l1, l10, -l5, -l9}};  s_f2 = news; Plane Surface(s_f2) = {{ll_f2}};
ll_f3 = newll; Curve Loop(ll_f3) = {{l2, l11, -l6, -l10}}; s_f3 = news; Plane Surface(s_f3) = {{ll_f3}};
ll_f4 = newll; Curve Loop(ll_f4) = {{l3, l12, -l7, -l11}}; s_f4 = news; Plane Surface(s_f4) = {{ll_f4}};
ll_f5 = newll; Curve Loop(ll_f5) = {{l4, l9, -l8, -l12}};  s_f5 = news; Plane Surface(s_f5) = {{ll_f5}};

sl = newsl; Surface Loop(sl) = {{s_f1, s_f2, s_f3, s_f4, s_f5, s_sym, af_surfs()}};
v_fluid = newv; Volume(v_fluid) = {{sl}};

Physical Surface("airframe") = {{af_surfs()}};
Physical Surface("symmetry") = {{s_sym}};
Physical Surface("farfield") = {{s_f1, s_f2, s_f3, s_f4, s_f5}};
Physical Volume("fluid") = {{v_fluid}};

// Smooth radial Distance+Threshold field from airframe skin
Mesh.MeshSizeExtendFromBoundary = 0;
Mesh.MeshSizeFromPoints = 0;
Mesh.MeshSizeFromCurvature = 0;
Mesh.MeshSizeMin = {min(0.20, lc_airframe * 0.4):.3f};
Mesh.MeshSizeMax = {lc_far};
{atol_line}
Field[1] = Distance;
Field[1].SurfacesList = {{af_surfs()}};

Field[2] = Threshold;
Field[2].InField = 1;
Field[2].SizeMin = {lc_airframe:.4f};
Field[2].SizeMax = {lc_far};
Field[2].DistMin = 0.3;
Field[2].DistMax = 120.0;

Background Field = 2;

Mesh.Algorithm = {alg_2d};
Mesh.Algorithm3D = {alg_3d};
Mesh.Optimize = 1;
Mesh.OptimizeNetgen = 1;
""".strip() + "\n"

    geo_path = out_dir / "half_domain.geo"
    su2_path = out_dir / "fluid.su2"
    geo_path.write_text(geo_text, encoding="ascii")

    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    with (out_dir / "gmsh.log").open("w", encoding="utf-8") as logf:
        proc = subprocess.run(
            [str(gmsh_path), str(geo_path.name), "-3", "-format", "su2", "-o", str(su2_path.name)],
            cwd=out_dir, stdout=logf, stderr=subprocess.STDOUT, timeout=timeout_s, **kwargs,
        )
    if proc.returncode != 0 or not su2_path.is_file():
        tail = (out_dir / "gmsh.log").read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
        raise RuntimeError(f"Gmsh failed (rc={proc.returncode}):\n" + "\n".join(tail))

    v_stats = verify_su2_mesh(su2_path)
    v_stats["elapsed_s"] = round(time.time() - t0, 2)
    if v_stats["zero_vol_tets"] > 0 or v_stats["volume_tets"] == 0 or v_stats["mixed_sign"]:
        raise RuntimeError(f"Invalid SU2 mesh: {v_stats}")
    return su2_path, v_stats


# Deterministic isotropic ClassifySurfaces + CreateGeometry meshing fallback ladder.
# Uses simplify_tol=0.0 (avoiding manifold3d >= 3.5 sharp-TE folding) and steps through
# clean surface chord/span discretizations & Gmsh 2D/3D algorithms while keeping identical
# isotropic radial Distance/Threshold sizing for consistent CFD accuracy across all designs.
ROBUST_GMSH_LADDER: tuple[tuple[int, int, float, float, int, int, float, float | None, int | None], ...] = (
    # (n_chord, n_body_y, lc_scale, classify_angle_deg, alg_2d, alg_3d, te_gap, angle_tol, threads_override)
    (49, 19, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (35, 15, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (75, 27, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (41, 17, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (35, 15, 1.00, 35.0, 1, 10, 0.0,    None,   None),
    (49, 19, 1.00, 35.0, 1, 10, 0.0,    None,   None),
    (35, 15, 1.00, 40.0, 6, 10, 0.0,    None,   None),
    (49, 19, 1.00, 40.0, 1,  1, 0.0,    0.001,  None),
    (31, 13, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (65, 25, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (35, 15, 0.95, 35.0, 6, 10, 0.0,    None,   None),
    (49, 19, 1.05, 40.0, 1,  1, 0.0,    0.001,  None),
    # Delaunay 3D + AngleToleranceFacetOverlap recovery tiers (eliminates 0.01-0.09 deg dihedral false rejects)
    (49, 19, 1.00, 35.0, 6,  1, 0.0,    0.001,  None),
    (35, 15, 1.00, 35.0, 6,  1, 0.0,    0.001,  None),
    (35, 15, 1.00, 35.0, 1,  1, 0.0,    0.001,  None),
    (35, 15, 1.00, 30.0, 1,  1, 0.0,    0.001,  1),
    (49, 19, 1.00, 40.0, 6,  1, 0.0,    0.001,  1),
    (35, 15, 1.04, 42.0, 1,  1, 0.0,    0.001,  None),
    (41, 17, 0.96, 35.0, 6,  1, 0.0,    0.001,  None),
    (31, 13, 1.00, 35.0, 1,  1, 0.0,    0.001,  None),
    (49, 19, 0.92, 45.0, 1,  1, 0.0,    0.0001, 1),
    (35, 15, 1.08, 28.0, 6,  1, 0.0,    0.0001, 1),
    (41, 17, 1.00, 35.0, 6,  1, 0.0005, 0.001,  None),
    (35, 15, 1.00, 40.0, 1,  1, 0.0005, 0.001,  None),
    (49, 19, 1.00, 35.0, 6,  1, 0.0010, 0.001,  None),
)


def build_and_mesh_half_model_robust(
    out_dir: Path,
    design: gen.Design18D | None = None,
    gmsh_exe: Path | None = None,
    lc_airframe: float = 0.45,
    lc_far: float = 45.0,
    threads: int = 4,
) -> tuple[Path, dict, dict]:
    """Build exact watertight half-model STL and generate verified isotropic fluid.su2.

    Walks ROBUST_GMSH_LADDER (caching each generated STL resolution once) until a clean
    positive-volume, zero-sliver SU2 volume mesh is produced.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    gmsh_path = gmsh_exe if gmsh_exe is not None else resolve_gmsh_executable()
    stl_cache: dict[tuple[int, int, float], tuple[Path, dict]] = {}
    last_exc: Exception | None = None
    total_bool_s = 0.0
    total_gmsh_s = 0.0

    for tier, (nc, ny, lc_scale, ang, a2, a3, te_g, atol, th_ov) in enumerate(ROBUST_GMSH_LADDER):
        key = (nc, ny, te_g)
        if key not in stl_cache:
            stl_dir = out_dir / f"_stl_{nc}_{ny}_{int(round(te_g * 10000))}"
            try:
                stl_p, b_info = build_watertight_half_stl(
                    stl_dir, design=design, n_chord=nc, n_body_y=ny, te_gap=te_g, simplify_tol_m=0.0
                )
                total_bool_s += float(b_info["elapsed_s"])
                stl_cache[key] = (stl_p, b_info)
            except Exception as exc:
                last_exc = exc
                continue
        stl_p, b_info = stl_cache[key]
        # Copy/link STL into out_dir root so fluid.su2 lands at out_dir/fluid.su2
        target_stl = out_dir / "v52_half_skin.stl"
        shutil.copy2(stl_p, target_stl)
        t_g = time.time()
        try:
            su2_p, m_info = mesh_half_domain_gmsh(
                target_stl,
                out_dir,
                gmsh_exe=gmsh_path,
                lc_airframe=lc_airframe * lc_scale,
                lc_far=lc_far,
                threads=(th_ov if th_ov is not None else threads),
                classify_angle_deg=ang,
                alg_2d=a2,
                alg_3d=a3,
                angle_tol_facet_overlap=atol,
                timeout_s=75,
            )
            total_gmsh_s += float(m_info["elapsed_s"])
            b_out = dict(b_info, elapsed_s=round(total_bool_s, 2), n_chord=nc, n_body_y=ny, te_gap=te_g, simplify_tol_m=0.0)
            m_out = dict(
                m_info,
                elapsed_s=round(total_gmsh_s, 2),
                mesh_tier=tier,
                lc_effective_m=round(lc_airframe * lc_scale, 4),
                classify_angle_deg=ang,
                alg_2d=a2,
                alg_3d=a3,
                angle_tol_facet_overlap=atol,
            )
            # Clean temporary STL cache subdirs
            for sub in out_dir.glob("_stl_*"):
                shutil.rmtree(sub, ignore_errors=True)
            return su2_p, b_out, m_out
        except Exception as exc:
            total_gmsh_s += round(time.time() - t_g, 2)
            last_exc = exc
            continue

    raise RuntimeError(f"All {len(ROBUST_GMSH_LADDER)} Gmsh tiers failed; last error: {last_exc}")


def main():
    ap = argparse.ArgumentParser(description="Generate v5.2 watertight half-model and Gmsh fluid.su2")
    ap.add_argument("--out-dir", type=Path, default=Path("v52_half_mesh"))
    ap.add_argument("--gmsh", type=str, default=None, help="Path to gmsh executable (or set GMSH_EXE)")
    ap.add_argument("--design-json", type=Path, default=None, help="Optional JSON dict overriding Design18D")
    ap.add_argument("--lc-airframe", type=float, default=0.60, help="Target skin triangle size in meters")
    ap.add_argument("--lc-far", type=float, default=45.0, help="Target farfield size in meters")
    ap.add_argument("--simplify-tol", type=float, default=0.008, help="manifold3d simplify tolerance (m)")
    ap.add_argument("--threads", type=int, default=8)
    args = ap.parse_args()

    design = gen.Design18D()
    if args.design_json is not None:
        raw = json.loads(args.design_json.read_text(encoding="utf-8"))
        design = gen.Design18D(**raw)

    half_stl, b_info = build_watertight_half_stl(
        args.out_dir, design=design, simplify_tol_m=args.simplify_tol
    )
    print("BOOLEAN UNION + HALF-CUT OK:", json.dumps(b_info, indent=2), flush=True)

    gmsh_exe = resolve_gmsh_executable(args.gmsh)
    su2_path, m_info = mesh_half_domain_gmsh(
        half_stl, args.out_dir, gmsh_exe=gmsh_exe,
        lc_airframe=args.lc_airframe, lc_far=args.lc_far, threads=args.threads,
    )
    print("GMSH VOLUME MESH READY:", json.dumps(m_info, indent=2), flush=True)
    (args.out_dir / "mesh_report.json").write_text(
        json.dumps({"boolean": b_info, "mesh": m_info}, indent=2), encoding="utf-8"
    )
    print(f"Wrote {su2_path}")


if __name__ == "__main__":
    main()
