# -*- coding: utf-8 -*-
"""SMO Publication Bilingual 12-Figure Generator (`figures/en/*.{pdf,png}`, `figures/zh/*.png`, `figures/source_tables/*.csv`).

Generates all 12 mandated SMO publication figures from a single shared data pipeline so English (submission vector PDF + 300 DPI PNG)
and Chinese (1:1 review 300 DPI PNG) figures are guaranteed identical in data, geometry, layout, and Okabe-Ito color encoding.

Usage:
  python msca_unified/plotting/generate_smo_bilingual_figures.py --figs all
  python msca_unified/plotting/generate_smo_bilingual_figures.py --figs 1,2,3,4,7,8,9,10,11
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

PLOTTING_DIR = Path(__file__).resolve().parent
if str(PLOTTING_DIR) not in sys.path:
    sys.path.insert(0, str(PLOTTING_DIR))

from smo_style import CSV_DIR, EN_DIR, ZH_DIR
from figs_part1_l1_l2 import make_fig01, make_fig02, make_fig03, make_fig04, make_fig05, make_fig06
from figs_part2_l3_cost import make_fig07, make_fig08, make_fig09, make_fig10, make_fig11, make_fig12

REGISTRY = {
    1: make_fig01,
    2: make_fig02,
    3: make_fig03,
    4: make_fig04,
    5: make_fig05,
    6: make_fig06,
    7: make_fig07,
    8: make_fig08,
    9: make_fig09,
    10: make_fig10,
    11: make_fig11,
    12: make_fig12,
}


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate SMO Bilingual (EN + ZH) 12-Figure Publication Suite")
    ap.add_argument("--figs", default="all", help="Comma-separated figure numbers (e.g. 1,2,3) or 'all'")
    args = ap.parse_args()

    t0 = time.perf_counter()
    if args.figs.strip().lower() == "all":
        wanted = list(range(1, 13))
    else:
        wanted = [int(x.strip()) for x in args.figs.split(",") if x.strip()]

    EN_DIR.mkdir(parents=True, exist_ok=True)
    ZH_DIR.mkdir(parents=True, exist_ok=True)
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[SMO BILINGUAL PLOTS] Generating {len(wanted)} bilingual figures (EN vector PDF+PNG + ZH PNG + source CSV): {wanted}", flush=True)
    for k in wanted:
        REGISTRY[k]()
    print(f"[SMO BILINGUAL PLOTS COMPLETE] {len(wanted)} figures done in {time.perf_counter() - t0:.1f}s.", flush=True)


if __name__ == "__main__":
    main()
