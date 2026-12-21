"""Run matched SU2 pressure-load checks on the generated outer mold lines."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

from geometry_build import HERE, OUT

sys.path.insert(0, str(OUT/'ma35-m02-incidence-limited-20261130'))
import study


def run(folder, mach, alphas):
    study.HERE = HERE
    study.exp.VARIANT = 'airframe'
    study.geom.build_mesh(folder)
    with ThreadPoolExecutor(max_workers=min(len(alphas), 2)) as pool:
        jobs = [pool.submit(study.run_case, folder, mach, alpha, 280, 3) for alpha in alphas]
        return [job.result() for job in jobs]


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('variant', choices=('without-tail', 'candidate', 'alternative', 'tail-up', 'incidence-adjusted'))
    parser.add_argument('mach', type=float)
    parser.add_argument('alpha', type=float, nargs='+')
    args = parser.parse_args()
    print(run(HERE/args.variant, args.mach, args.alpha), flush=True)


