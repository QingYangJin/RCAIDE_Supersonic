from pathlib import Path
import json
import re
import sys

path = Path("Softwares/RCAIDE/outputs/ma35-wing-incidence-cap3-20261130")
p = path / "run_candidates.py"
source = p.read_text(encoding="utf-8")
source = source.replace("study.RUNS = study.exp.HERE = CASES", "study.HERE = HERE\nstudy.RUNS = study.exp.HERE = CASES")
p.write_text(source, encoding="utf-8")
sys.path.insert(0, str(path))
import run_candidates as r

for log in sorted(r.CASES.glob("*/with-v-tail/coarse/M*/solver.log")):
    if "Exit Success (SU2_CFD)" not in log.read_text(encoding="utf-8", errors="replace"):
        continue
    cfg = dict(tuple(v.strip() for v in row.split("=", 1)) for row in
               log.with_name("case.cfg").read_text().splitlines() if "=" in row)
    data = dict(mach=float(cfg["MACH_NUMBER"]), alpha_deg=float(cfg["AOA"]),
                iter_limit=int(cfg["ITER"]), mesh="coarse", order=1,
                exit_code=0, stable=False, case=str(log.parent.relative_to(r.HERE)))
    r.study.read_history(log.with_name("history.csv"), data, cruise=True)
    assert data["iterations"] == data["iter_limit"]
    log.with_name("result.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(log.parent.parents[2].name, data["alpha_deg"], data["stable"], data["cl"], data["cd_p"])

