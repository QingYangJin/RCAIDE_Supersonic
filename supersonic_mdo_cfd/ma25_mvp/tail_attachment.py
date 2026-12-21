"""Conform tail roots to the primary shell and export their exterior union."""

from dataclasses import dataclass, replace

import numpy as np


@dataclass(frozen=True)
class TailPlacement:
    axial_shift_m: float = 0.
    span_scale: float = 1.

    def apply(self, surface):
        if (not np.isfinite([self.axial_shift_m, self.span_scale]).all()
                or self.span_scale <= 0):
            raise ValueError("Tail shift must be finite and span scale must be positive")
        x, y, z = surface.origin_m
        return replace(surface, origin_m=(x + self.axial_shift_m, y, z),
                       span_m=tuple(self.span_scale * span for span in surface.span_m))


def extend_root(skins, body, center_z):
    """Continue each root chord station along a ray into the actual primary skin."""
    root = skins[:, 0]
    center = np.column_stack((root[0, :, 0], np.zeros(root.shape[1]),
                              np.full(root.shape[1], center_z)))
    radial = root - center
    scales = np.empty(root.shape[:2])
    for skin, vectors in enumerate(radial):
        for i, (start, vector) in enumerate(zip(center, vectors)):
            radial_length = np.linalg.norm(vector)
            if radial_length <= 1e-9:
                raise ValueError("Tail root coincides with the aircraft centerline")
            unit = vector / radial_length
            hits = body.ray_cast(tuple(start), tuple(start + 30 * unit))
            if not hits or np.dot(hits[0].normal, unit) <= 0:
                raise ValueError("Tail root station has no enclosing primary cross-section")
            radius = np.linalg.norm(np.asarray(hits[0].position) - start)
            scales[skin, i] = radius / radial_length
    scale = np.minimum(0.90, 0.65 * scales.min(axis=0))
    buried = center + scale[None, :, None] * radial
    extended = np.concatenate((buried[:, None], skins), axis=1)
    nominal_outside = np.mean(scales.mean(axis=0) < 1.0)
    return extended, {"nominal_root_stations_outside_fraction": float(nominal_outside),
                      "max_root_extension_m": float(np.linalg.norm(root - buried, axis=-1).max())}


def _fuselage_seams(faces, names, tail_names):
    edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    paired = np.lexsort(edges.T).reshape(-1, 2)
    neighbors = np.repeat(names, 3)[paired]
    interface = neighbors[:, 0] != neighbors[:, 1]
    counts = {}
    for tail in tail_names:
        match = interface & (neighbors == tail).any(axis=1)
        if not match.any() or not np.all((neighbors[match] == "fuselage").any(axis=1)):
            raise ValueError(f"Tail root '{tail}' must attach only to the fuselage")
        counts[tail] = int(match.sum())
    return counts


def union_tail_shells(vertices, faces, regions, tail_surfaces, center_z):
    from .airframe import _assemble, _orient_mesh

    if len({surface.name for surface in tail_surfaces}) != len(tail_surfaces):
        raise ValueError("Each tail family can only occur once in the geometry parameters")
    try:
        from manifold3d import Error, Manifold, Mesh64, OpType
    except ImportError as error:
        raise ValueError("Tail-root joining requires the manifold3d package") from error

    provenance = []

    def solid(points, triangles, names):
        start = sum(len(part) for part in provenance)
        provenance.append(names)
        source = Manifold.reserve_ids(1)
        mesh = Mesh64(np.ascontiguousarray(points, dtype=np.float64),
                      np.ascontiguousarray(triangles, dtype=np.uint64),
                      run_index=np.array([0, 3 * len(triangles)], dtype=np.uint64),
                      run_original_id=np.array([source], dtype=np.uint32),
                      face_id=np.arange(start, start + len(triangles), dtype=np.uint64))
        result = Manifold(mesh)
        if result.status() != Error.NoError or result.is_empty():
            raise ValueError(f"Could not form closed solid '{names[0]}': {result.status()}")
        return result

    body = solid(vertices, faces, regions)
    appendages, checks = [], {}
    for surface in tail_surfaces:
        right = surface.surface_grid()
        if np.min(right[..., 1]) <= 0:
            raise ValueError(f"Mirrored {surface.name} shells cross the symmetry plane")
        right, check = extend_root(right, body, center_z)
        checks[surface.name] = check
        for side, reflection in (("right", 1), ("left", -1)):
            skins = right * [1, reflection, 1]
            name = f"{surface.name}_{side}"
            patches = [(name, patch) for patch in (*skins, skins[:, 0], skins[:, -1])]
            tail_v, tail_f, tail_r, _, _ = _assemble(patches)
            tail = solid(tail_v, tail_f, tail_r)
            overlap = (body ^ tail).volume()
            if overlap <= 0:
                raise ValueError(f"Tail root '{name}' does not intersect the primary shell")
            checks[surface.name][f"{side}_overlap_volume_m3"] = overlap
            appendages.append(tail)
    joined = Manifold.batch_boolean([body, *appendages], OpType.Add)
    if joined.status() != Error.NoError or len(joined.decompose()) != 1 or joined.genus() != 0:
        raise ValueError("Tail-root union must produce one closed shell without handles")
    exterior = joined.to_mesh64()
    names = np.concatenate(provenance)[np.asarray(exterior.face_id, dtype=int)]
    if set(names) != set(np.concatenate(provenance)):
        raise ValueError("Tail-root union lost an exterior component")
    result = _orient_mesh(np.asarray(exterior.vert_properties[:, :3]),
                          np.asarray(exterior.tri_verts, dtype=np.int64), names)
    tail_names = [f"{surface.name}_{side}" for surface in tail_surfaces
                  for side in ("right", "left")]
    seams = _fuselage_seams(result[1], result[2], tail_names)
    for name, count in seams.items():
        family, side = name.rsplit("_", 1)
        checks[family][f"{side}_fuselage_seam_edges"] = count
    return (*result, checks)
