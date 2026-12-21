"""Check pressure integration against the last SU2 coefficient row."""
import csv
import json
import math

from solve import HERE
from postprocess import reduce_case

display_columns = {"Cl":"C_roll"}
records=[]
with (HERE/"wall-pressure-C.csv").open(newline="", encoding="utf-8-sig") as stream:
    for wall in csv.DictReader(stream):
        if wall["region"]!="total":
            continue
        result=reduce_case(HERE / wall["path"] / "condition.json")
        errors = {key:abs(float(wall[display_columns.get(key,key)])-result[key+"_last"])
                  for key in ("CY","CFz_up","Cl","Cm","Cn")}
        records.append(dict(path=wall["path"], errors=errors))
if not records:
    raise SystemExit("No completed restart to check")
limits=dict(CY=1e-8, CFz_up=1e-8, Cl=2e-5, Cm=2e-5, Cn=2e-5)
passed=all(max(r["errors"][k] for r in records)<=limit for k,limit in limits.items())
receipt=dict(passed=passed, checked=len(records), limits=limits,
             maximum_error={k:max(r["errors"][k] for r in records) for k in limits},
             cases=records)
(HERE/"wall-integration-check.json").write_text(json.dumps(receipt,indent=2))
print(json.dumps({k:v for k,v in receipt.items() if k!="cases"},indent=2))
raise SystemExit(int(not passed))


