"""Generate the current wing-body with interchangeable tail geometry."""
import argparse
from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
import sys

import numpy as np
import trimesh
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
SOURCE = OUT / 'ma25-ch04-sec02-uniform3-20261130'
OLDER = OUT / 'ma35-cst-exposed-wing-20261129'
sys.path.insert(0, str(OLDER))
from build_geometry import generate_airframe, load_baseline, VspWing
from ma25_mvp.tail_surfaces import TailFoil, TailSurface


@dataclass(frozen=True)
class DesignedTail(TailSurface):
    incidence_deg: float = 0.
    reflex: float = 0.
    ruddervator_deg: float = 0.

    def surface_grid(self):
        original = super().surface_grid()
        # Each interpolated station has the same normalized chord distribution.
        leading = original[0, :, :1, :]
        chord = original[0, :, -1:, 0] - leading[..., 0]
        xi = (original[..., 0] - leading[..., 0]) / chord
        span, normal = self.frame
        center = leading + .25 * chord[..., None] * np.array([1., 0., 0.])
        relative = original - center
        x = relative[..., 0]
        n = relative @ normal + chord*camber(xi, self.reflex)
        s = relative @ span
        # Hinge at 70% chord; blend at the spanwise ends.
        if self.ruddervator_deg:
            u = np.linspace(0., 1., x.shape[1])
            blend = np.clip(np.minimum(u-.17,.94-u)/.08,0.,1.)
            flap = np.radians(self.ruddervator_deg)*blend[None,:,None]*(xi>=.70)
            hinge = .45*chord
            n_h = np.interp(.70,xi[0,0],n[0,0]/chord[0,0])*chord
            x, n = hinge+(x-hinge)*np.cos(flap)-(n-n_h)*np.sin(flap), n_h+(x-hinge)*np.sin(flap)+(n-n_h)*np.cos(flap)
        angle = np.radians(self.incidence_deg)
        rotated_x = x*np.cos(angle) + n*np.sin(angle)
        rotated_n = n*np.cos(angle) - x*np.sin(angle)
        return center + rotated_x[..., None]*[1., 0., 0.] + s[..., None]*span + rotated_n[..., None]*normal


def camber(x, reflex):
    return reflex*(-.75*np.sin(np.pi*x) - .65*np.sin(2*np.pi*x))


def design_surfaces(d):
    v_foil = TailFoil((d['tc']/2,), (-d['tc']/2,), .42)
    v_tail = DesignedTail('vertical_tail', (d['x_v'], 2.6, 1.35), d['cant'],
                          (0., 3.2, 8.1), tuple(np.array([0., .34, 1.])*d['span']),
                          tuple(d['chord']*np.array([1., .68, .28])), (v_foil,)*3,
                          d['incidence'], d['reflex'], d.get('tail_deflection',0.))
    f_foil = TailFoil((.025,), (-.025,), .42)
    fin = DesignedTail('ventral_fin', (d['x_f'], 1.10, -.85), -90.,
                       (0., min(3., d['height'])), (0., d['height']),
                       (d['fin_chord'], .60*d['fin_chord']), (f_foil,)*2)
    return v_tail, fin


def build(folder, tails):
    folder.mkdir(parents=True, exist_ok=True)
    front, cargo, body, junction, foil, _, _ = load_baseline()
    reference = VspWing(**json.loads((SOURCE/'geometry.json').read_text())['geometry']['wing'])
    x, y, z = reference.leading[0]
    junction = replace(junction, wing_root_x_m=x, wing_root_y_m=y, wing_root_z_m=z)
    model, _ = generate_airframe(front, cargo, body, junction, foil, vsp_wing=reference,
             airfoil_directory=folder, chordwise_points=121, fairing_spanwise_points=65,
             tail_surfaces=tails, join_tail_roots=bool(tails),
             forebody_incidence_deg=-.5, wing_incidence_deg=(3., 0., 0.))
    mesh = trimesh.Trimesh(model.vertices, model.faces, process=False)
    if not mesh.is_volume or mesh.euler_number != 2:
        raise ValueError('Tail installation must form one closed genus-zero volume')
    tags = model.regions
    points, faces = model.vertices, model.faces
    with np.load(SOURCE/'tagged-source-surface.npz') as ref:
        for name in ('main_wing', 'forebody_upper', 'forebody_lower', 'forebody_transition', 'wing_body_fairing'):
            a = points[np.unique(faces[tags == name])]
            b = ref['points'][np.unique(ref['triangles'][ref['regions'] == name])]
            if max(cKDTree(a).query(b)[0].max(), cKDTree(b).query(a)[0].max()) > 2e-6:
                raise ValueError(f'Changed protected surface: {name}')
    mesh.export(folder/'airframe.stl')
    np.savez_compressed(folder/'tagged-source-surface.npz', points=points, triangles=faces, regions=tags)
    part_stats = {}
    for part in ('vertical_tail', 'ventral_fin'):
        f = points[faces[np.char.startswith(tags, part)]]
        if not len(f):
            continue
        normal = np.cross(f[:, 1]-f[:, 0], f[:, 2]-f[:, 0])/2
        face_area = np.linalg.norm(normal, axis=1)
        directional = .5*normal**2/np.maximum(face_area[:, None], 1e-30)
        part_stats[part] = dict(wetted_m2=float(face_area.sum()), lift_area_m2=float(directional[:, 2].sum()),
            side_area_m2=float(directional[:, 1].sum()), lift_x_m=float(np.average(f.mean(axis=1)[:, 0], weights=directional[:, 2])),
            side_x_m=float(np.average(f.mean(axis=1)[:, 0], weights=directional[:, 1])), bounds_m=[f.min(axis=(0, 1)).tolist(), f.max(axis=(0, 1)).tolist()])
    report = dict(hash=model.geometry_hash, closed=True, triangles=len(faces), bounds_m=mesh.bounds.tolist(),
                  tail_parameters=[asdict(s) for s in tails], installed_surfaces=part_stats,
                  root_checks=model.tail_root_checks)
    (folder/'geometry.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    if tails:
        x = np.linspace(0, 1, 241)
        for s in tails:
            coordinates = s.sections[0].ordinates(x) + camber(x, s.reflex)
            np.savetxt(folder/f'{s.name}-airfoil.csv', np.column_stack([x, *coordinates]),
                       delimiter=',', header='x_over_c,upper_over_c,lower_over_c', comments='')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('variant', choices=('without-tail', 'candidate', 'alternative', 'tail-up', 'incidence-adjusted'))
    args = parser.parse_args()
    key = 'candidate' if args.variant in ('tail-up','incidence-adjusted') else args.variant
    params = json.loads((HERE/'screen.json').read_text())[key] if key != 'without-tail' else None
    if args.variant == 'tail-up':
        params['tail_deflection'] = 8.
    if args.variant == 'incidence-adjusted':
        params['incidence'] = -12.5
    print(build(HERE/args.variant, design_surfaces(params) if params else ()), flush=True)



