"""Estimate the open-loop pitch moment at weight balance from sampled alpha."""
import json
import math

from postprocess import HERE, REF, STATION_SCALE, write_csv

payload=json.loads((HERE/"results.json").read_text(encoding="utf8"))
rows=[]
for state in ("A","E","B","C"):
    for variant in ("with-v-tail","without-v-tail"):
        for order in (1,2):
            for level in ("coarse","refined"):
                cases=sorted((r for r in payload["cases"] if r["state"]==state and r["variant"]==variant
                              and r["level"]==level and r["order"]==order and r["beta"]==0.
                              and r["iterations"]>=30 and r["exit_code"]==0),key=lambda r:r["alpha"])
                for low, high in zip(cases,cases[1:]):
                    target=low["weight_balance_cl"]
                    if not low["CL"]<=target<high["CL"]:
                        continue
                    fraction=(target-low["CL"])/(high["CL"]-low["CL"])
                    interp=lambda key: low[key]+fraction*(high[key]-low[key])
                    cg=low["cg"]
                    cm=interp("Cm")
                    cfz=interp("CFz_up")
                    cm_mapped=cm+cg*(STATION_SCALE-1.)/REF["chord"]*cfz
                    ref_moment=low["dynamic_pressure"]*REF["area"]*REF["chord"]/1000.
                    rows.append(dict(state=state,variant=variant,order=order,level=level,
                                     alpha_lo=low["alpha"],alpha_hi=high["alpha"],alpha_balance_deg=interp("alpha"),
                                     target_CL=target,bracketing_histories_stable=low["history_stable"] and high["history_stable"],
                                     cg_report_m=cg,cg_scaled_m=STATION_SCALE*cg,
                                     Cm_balance_at_report_cg=cm,Cm_balance_at_scaled_cg=cm_mapped,
                                     counter_moment_report_cg_kNm=-cm*ref_moment,
                                     counter_moment_scaled_cg_kNm=-cm_mapped*ref_moment))
write_csv("pitch-at-weight-balance.csv",rows)
print(f"{len(rows)} bracketed weight-balance estimates")

