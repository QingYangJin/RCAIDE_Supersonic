# -*- coding: utf-8 -*-
"""翼内油箱容积：自实现稳健版本。

RCAIDE 原函数 compute_segment_meshes.py:23-30 对 Polygon(...).buffer(0) 直接取 .exterior，
裁剪后的翼型截面退化为 MultiPolygon 时抛 AttributeError（已实测）。
本实现取最大面积多边形并记录退化告警，容积完全可控可审计。
"""
import io, os, math
import numpy as np
from shapely import Polygon
import trimesh


def largest_polygon(geom_obj):
    if geom_obj is None or geom_obj.is_empty:
        return None, 'EMPTY'
    gt = geom_obj.geom_type
    if gt == 'Polygon':
        return geom_obj, None
    if gt in ('MultiPolygon', 'GeometryCollection'):
        polys = [g for g in getattr(geom_obj, 'geoms', [])
                 if g.geom_type == 'Polygon' and not g.is_empty]
        if not polys:
            return None, 'NO_POLYGON_IN_' + gt
        tot = sum(p.area for p in polys)
        best = max(polys, key=lambda p: p.area)
        return best, 'DEGENERATE_%s(kept %.1f%% of area)' % (gt, 100 * best.area / tot)
    return None, 'UNSUPPORTED_' + gt


def segment_mesh(x_in, y_in, x_out, y_out, L, spanwise_shift):
    warn = []
    p_in, w1 = largest_polygon(Polygon(list(zip(x_in, y_in))).buffer(0))
    p_out, w2 = largest_polygon(Polygon(list(zip(x_out, y_out))).buffer(0))
    if w1: warn.append('inner:' + w1)
    if w2: warn.append('outer:' + w2)
    if p_in is None or p_out is None:
        return None, 'MESH_EMPTY:' + ';'.join(warn)
    x1, y1 = p_in.exterior.xy
    x2, y2 = p_out.exterior.xy
    pts1 = np.column_stack((x1[:-1], y1[:-1], np.zeros(len(x1) - 1)))
    pts2 = np.column_stack((x2[:-1], y2[:-1], np.full(len(x2) - 1, L)))
    try:
        m = trimesh.convex.convex_hull(np.vstack([pts1, pts2]))
    except Exception as e:
        return None, 'CONVEX_HULL_FAIL:%s' % str(e)[:120]
    T = np.eye(4); T[2, 3] = spanwise_shift
    m.apply_transform(T)
    m.apply_transform(trimesh.transformations.rotation_matrix(np.deg2rad(90), [1, 0, 0], [0, 0, 0]))
    return m, (';'.join(warn) or None)


def wing_tank_volume(wing, chord_start, chord_end, scale_factor=0.85,
                     seg_bounds=('root', 'section_2')):
    """真实翼内可用容积：前/后梁之间，按翼型坐标裁剪后逐段凸包。

    返回 dict：net_volume_m3 / gross_before_scale_m3 / per_segment / warnings / ok / centroid
    """
    seg_keys = []
    collect = False
    for tag in wing.segments.keys():
        if tag == seg_bounds[0]:
            collect = True
        if collect:
            seg_keys.append(tag)
        if tag == seg_bounds[1]:
            break
    if len(seg_keys) < 2:
        return {'net_volume_m3': 0.0, 'per_segment': [], 'ok': False,
                'warnings': ['SEG_BOUNDS_NOT_FOUND:%s' % (seg_bounds,)]}
    symm = wing.xz_plane_symmetric
    rc = float(wing.chords.root)
    meshes, per_seg, warnings = [], [], []
    for i in range(len(seg_keys) - 1):
        inner = wing.segments[seg_keys[i]]
        outer = wing.segments[seg_keys[i + 1]]
        gi = getattr(inner.airfoil, 'geometry', None)
        go = getattr(outer.airfoil, 'geometry', None)
        if gi is None or go is None:
            warnings.append('AIRFOIL_GEOMETRY_MISSING:%s->%s' % (seg_keys[i], seg_keys[i + 1]))
            continue
        L = (outer.percent_span_location - inner.percent_span_location) * float(wing.spans.projected) / (symm + 1)
        shift = inner.percent_span_location * float(wing.spans.projected) / 2
        ci = inner.root_chord_percent * rc
        co = outer.root_chord_percent * rc
        xi = np.asarray(gi.x_coordinates, float)[:-1] * ci + inner.origin[0][0]
        yi = np.asarray(gi.y_coordinates, float)[:-1] * ci + inner.origin[0][2]
        xo = np.asarray(go.x_coordinates, float)[:-1] * co + outer.origin[0][0]
        yo = np.asarray(go.y_coordinates, float)[:-1] * co + outer.origin[0][2]
        mi = (xi >= inner.origin[0][0] + ci * chord_start) & (xi <= inner.origin[0][0] + ci * chord_end)
        mo = (xo >= outer.origin[0][0] + co * chord_start) & (xo <= outer.origin[0][0] + co * chord_end)
        if mi.sum() < 4 or mo.sum() < 4:
            warnings.append('TOO_FEW_POINTS:%s->%s(in=%d,out=%d)' % (seg_keys[i], seg_keys[i + 1], int(mi.sum()), int(mo.sum())))
            continue
        m, w = segment_mesh(xi[mi], yi[mi], xo[mo], yo[mo], L, shift)
        if w:
            warnings.append('%s->%s:%s' % (seg_keys[i], seg_keys[i + 1], w))
        if m is None:
            continue
        meshes.append(m)
        per_seg.append({'seg': '%s->%s' % (seg_keys[i], seg_keys[i + 1]),
                        'L_m': float(L), 'volume_m3': float(m.volume),
                        'n_pts': [int(mi.sum()), int(mo.sum())]})
    if not meshes:
        return {'net_volume_m3': 0.0, 'per_segment': per_seg, 'warnings': warnings, 'ok': False}
    comb = trimesh.util.concatenate(meshes)
    gross = float(comb.volume)
    comb.apply_transform(trimesh.transformations.scale_matrix(scale_factor, origin=comb.centroid))
    if symm:
        half = comb.copy()
        half.vertices = (np.diag([1, -1, 1]) @ half.vertices.T).T
        half.faces = half.faces[:, ::-1]
        comb = trimesh.util.concatenate([comb, half])
    return {'net_volume_m3': float(comb.volume), 'gross_before_scale_m3': gross,
            'per_segment': per_seg, 'warnings': warnings, 'ok': True,
            'centroid': [float(v) for v in comb.centroid]}
