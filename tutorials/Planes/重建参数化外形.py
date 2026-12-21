"""Replay the selected Ma25 exterior into a new directory; no CFD is run."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys

RCAIDE_ROOT = Path(r'D:\25\Softwares\RCAIDE')
SELECTED_SCRIPT = RCAIDE_ROOT / 'outputs/ma25-tail-trim-drag-20261207/run.py'
REFERENCE = RCAIDE_ROOT / 'outputs/ma25-tail-trim-drag-20261207/tail-plus-1deg-outer-washout/geometry.json'
CASE = 'tail-plus-1deg-outer-washout'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path,
                        help='New output directory; must not already exist')
    parser.add_argument('--wing-angles', type=float, nargs=4, metavar=('ROOT', 'KINK', 'OUTBOARD', 'TIP'),
                        help='Four local wing incidence angles in degrees')
    parser.add_argument('--tail-incidence', type=float, help='V-tail incidence in degrees, using the model convention')
    parser.add_argument('--tail-reflex', type=float, help='V-tail dimensionless reflex parameter')
    args = parser.parse_args()
    target = args.output.resolve()
    if target.exists():
        raise FileExistsError(f'Choose a new output directory: {target}')
    if not SELECTED_SCRIPT.is_file():
        raise FileNotFoundError(f'Original geometry generator is required: {SELECTED_SCRIPT}')

    sys.path.insert(0, str(RCAIDE_ROOT))
    spec = importlib.util.spec_from_file_location('ma25_selected_geometry', SELECTED_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original_angles, original_tail = module.CASES[CASE]
    angles = list(args.wing_angles) if args.wing_angles else list(original_angles)
    tail = dict(original_tail)
    if args.tail_incidence is not None:
        tail['incidence'] = args.tail_incidence
    if args.tail_reflex is not None:
        tail['reflex'] = args.tail_reflex

    target.mkdir(parents=True, exist_ok=False)
    module.HERE = target
    module.generate('airframe', angles, tail)
    generated = json.loads((target / 'airframe/geometry.json').read_text())
    expected = json.loads(REFERENCE.read_text())
    info = {
        'source_script': str(SELECTED_SCRIPT),
        'source_case': CASE,
        'wing_local_incidence_deg': angles,
        'tail_overrides': tail,
        'generated_geometry_hash': generated['geometry_hash'],
        'selected_geometry_hash': expected['geometry_hash'],
        'matches_selected_geometry': generated['geometry_hash'] == expected['geometry_hash'],
    }
    (target / 'replay-info.json').write_text(json.dumps(info, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(info, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
