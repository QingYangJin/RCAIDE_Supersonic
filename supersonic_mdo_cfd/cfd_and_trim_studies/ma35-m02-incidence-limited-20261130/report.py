"""Write the local Chinese optimization report from the archived results."""
import html
import json
from pathlib import Path

import numpy as np

from figures import collect, name
from search import (CUTOFF_HEAVY, CUTOFF_NOMINAL, FIELDS, OBJECTIVES, direct_table,
                    objective_means, write_csv)
from study import FORE, HERE, HIGH, LOW, OLD, ZERO, root

INFO = HERE/"search-initial.json"
LABELS = {"balanced":"折中构型", "max_cruise_ld_p":"首轮升阻比候选",
          "max_cruise_cl":"巡航与低速升力优先"}


def table(headers, rows):
    h = "".join(f"<th>{s}</th>" for s in headers)
    body = "".join("<tr>"+"".join(f"<td>{s}</td>" for s in row)+"</tr>" for row in rows)
    return f"<table><thead><tr>{h}</tr></thead><tbody>{body}</tbody></table>"


def values(point, direct):
    try:
        high=np.array([[float(direct[point,3.5,a][k]) for k in ("cl","cd_p")] for a in HIGH])
        low=np.array([float(direct[point,.2,a]["cl"]) for a in LOW])
    except KeyError:
        return None
    return objective_means(high[None,...],low[None,...])[0]


def render():
    info=json.loads(INFO.read_text())
    direct=collect("coarse")
    fast=collect("screen")
    candidates=[]
    for key,label in LABELS.items():
        spec=info["candidates"][key]
        candidates.append((label,tuple(spec["design"]),spec))
    previous_points=[("旧基准（超限）",(FORE,*OLD)),("原始零角度对照",(0.,*ZERO)),
                     ("同前体零翼根角对照",(FORE,*ZERO)),("旧构型仅降翼根角",(FORE,2.,-.5,-1.))]
    selected=previous_points+[(label,x) for label,x,_ in candidates]
    def report_label(point):
        return dict((x,label) for label,x in selected).get(point,name(point))
    data=[]
    for label,x in selected:
        actual=values(x,direct)
        spec=next((p for _,px,p in candidates if px==x),None)
        if actual is not None:
            data.append((label,*(f"{v:+g}°" for v in x[1:]),
                         f"{actual[0]:.3f}", f"{actual[1]:.5f}", f"{actual[2]:.5f}", "整机 CFD"))
        if spec is not None:
            v=spec["objectives"]
            data.append((label,*(f"{t:+g}°" for t in x[1:]),
                         f"{v[0]:.3f}", f"{v[1]:.5f}", f"{v[2]:.5f}", "首轮代理模型"))
    replay_errors = []
    for label, point, pred in candidates:
        actual = values(point, direct)
        if actual is not None:
            errors = actual - np.asarray(pred["objectives"])
            replay_errors.append([label, *(f"{v:+.5g}" for v in errors)])
    rows=[]
    discrepancies=[]
    for label,x in selected:
        for m,a in sorted((m,a) for p,m,a in direct if p==x):
            r=direct[x,m,a]
            rows.append([label,f"{m:g}",f"{a:g}°",f'{float(r["cl"]):.5f}',f'{float(r["cd_p"]):.5f}',
                         f'{float(r["ld_p"]):.3f}',f'{float(r["cm"]):.5f}'])
            if (x,m,a) in fast:
                rr=fast[x,m,a]
                discrepancies.append([label,f"{m:g}",f"{a:g}°",
                                       f'{rr["cl"]-float(r["cl"]):+.5f}',
                                       f'{rr["cd_p"]-float(r["cd_p"]):+.5f}'])
    exact45=[]
    exact45_rows=[]
    for label,x in selected:
        r=direct.get((x,3.5,4.5))
        if r is not None:
            cl,cd,ld=[float(r[k]) for k in ("cl","cd_p","ld_p")]
            exact45_rows.append(dict(label=label,source="CFD",cl=cl,cd_p=cd,ld_p=ld))
            exact45.append([label,"整机 CFD",f"{cl:.5f}",f"{cd:.5f}",f"{ld:.3f}",
                            f"{cl-CUTOFF_NOMINAL:+.5f}",f"{cl-CUTOFF_HEAVY:+.5f}"])
    for label,x,rec in candidates:
        p=np.asarray(rec["high"])
        cp=np.array([np.interp(4.5,HIGH,p[:,k]) for k in range(2)])
        cl,cd=cp
        exact45_rows.append(dict(label=label,source="surrogate_linear_interpolation",cl=cl,cd_p=cd,ld_p=cl/cd))
        exact45.append([label,"代理模型线性插值",f"{cl:.5f}",f"{cd:.5f}",f"{cl/cd:.3f}",
                        f"{cl-CUTOFF_NOMINAL:+.5f}",f"{cl-CUTOFF_HEAVY:+.5f}"])
    write_csv(HERE/"cruise-alpha-4p5.csv",exact45_rows)

    unstable=[]
    for path in (HERE/"cases").glob("*/with-v-tail/coarse/*/result.json"):
        item=json.loads(path.read_text())
        if item["stable"]:
            continue
        folder=path.parents[3]
        geo=json.loads((folder/"geometry.json").read_text())
        point=tuple(geo[k] for k in FIELDS)
        spread=item.get("cl_span")
        unstable.append([report_label(point), f'{item["mach"]:g}', f'{item["alpha_deg"]:g}°',
                         f"{spread:.5f}" if spread is not None else "—"])
    complete = direct_table("coarse")
    passed=[x for x in complete if x["pareto"]]
    direct_rows=[[report_label(tuple(r[k] for k in FIELDS)),*(f"{r[k]:.5g}" for k in OBJECTIVES)]
                 for r in passed]
    x=candidates[0][1]
    folder=root(x[1:],x[0])
    rec=json.loads((folder/"geometry.json").read_text())
    geom_rel=(folder/"with-v-tail.stl").relative_to(HERE).as_posix()
    leading = np.asarray(rec["geometry"]["wing"]["leading"])
    sweeps = np.rad2deg(np.arctan2(np.diff(leading[:,0]), np.diff(leading[:,1]))) + np.asarray(rec["delta_planform_sweeps_deg"][0])
    case_count=sum(1 for p,m,a in direct if p[0]==FORE and p[1] != OLD[0])
    mae=info["leave_one_design_out"]["mae"]
    status=f"按原研究网格已取得 {case_count} 个约束内收敛工况，其中 {len(complete)} 个构型覆盖全部六个目标采样点。"
    support=(f"巡航模型使用 {info['high_training_designs']} 个构型的 {info['high_training_points']} 个工况。"
             f"按构型留一检验的巡航平均绝对误差为 C<sub>L</sub> {mae[0]:.5f}、"
             f"C<sub>D,p</sub> {mae[1]:.5f}、L/D<sub>p</sub> {mae[2]:.3f}。极限扭转附近样本稀疏。"
             "低速模型用两组整机 CFD 校准 RCAIDE 涡格法的局部安装角和扭转响应。")
    updated_path = HERE / "updated-search.json"
    updated_table = ""
    if updated_path.is_file():
        updated = json.loads(updated_path.read_text())
        entries = []
        for key,label in LABELS.items():
            candidate = updated["candidates"][key]
            entries.append((label, *(f"{v:+g}°" for v in candidate["design"][1:]),
                            *(f"{value:.5g}" for value in candidate["objectives"])))
        updated_table = ("<h2>纳入整机复算后的代理模型</h2><p>第二轮用新收敛的同网格工况更新响应面。"
                         "下列角度由更新后的模型给出，其气动数据仍为模型估计。</p>"
                         + table(("构型","翼根角","扭转 1","扭转 2","巡航平均 L/D<sub>p</sub>",
                                  "巡航平均 C<sub>L</sub>","低速平均 C<sub>L</sub>"),entries)
                         + '<p><a href="updated-pareto.csv">更新后的预测非支配点</a></p>')
    body=f"""
    <h1>主翼安装角受限的巡航与低速气动优化</h1>
    <p>翼根安装角搜索 −2° 至 +2°，两处扭转量各自以翼根为基准取 −3° 至 +3°。前体安装角固定为 −0.5°。折中构型主翼各控制站的局部安装角为 +2.0°、+2.7°、+2.3°、+2.3°，外露主翼投影面积 {rec['projected_area_m2']:.2f} m²。两段主翼的前缘后掠角分别为 {sweeps[0]:.2f}° 和 {sweeps[1]:.2f}°，翼尖收尾段为 {sweeps[2]:.2f}°。</p>
    <p>巡航 Ma 3.5，26 km，迎角 3°、4°、5°。低速 Ma 0.2，海平面，迎角 3°、6.5°、10°。各目标以辛普森积分除以区间长度。统一使用 1,200 m² 参考面积和零舵偏。</p>
    <p>{status}代理模型以 0.1° 为步长枚举了 {info['searched']:,} 组参数，得到 {info['front']:,} 个预测非支配点。折中点按三个目标归一化后到各单项理想值的距离选择。</p>
    <img src="geometry.png" alt="折中构型三维视图">
    <p><a href="geometry-3d.html">交互三维几何</a> · <a href="{geom_rel}">折中构型 STL</a></p>
    <h2>迎角区间目标</h2>
    {table(("构型","翼根角","扭转 1","扭转 2","巡航平均 L/D<sub>p</sub>","巡航平均 C<sub>L</sub>","低速平均 C<sub>L</sub>","来源"),data)}
    <img src="aero-polars.png" alt="巡航和低速气动曲线">
    <p>实线和圆点为整机 CFD，虚线为首轮代理模型。在 3°–5° 和 3°–10° 之外不外推图中曲线。</p>
    <img src="pareto.png" alt="三目标帕累托前沿">
    <p>{support}</p>
    <p>下表为整机复算区间平均值减去首轮预测值。</p>
    {table(("构型","Δ 巡航 L/D<sub>p</sub>","Δ 巡航 C<sub>L</sub>","Δ 低速 C<sub>L</sub>"),replay_errors)}
    <h2>Ma 3.5、4.5° 巡航对比</h2>
    <p>旧研究的名义与重载巡航平飞参考 C<sub>L</sub> 分别为 {CUTOFF_NOMINAL:.5f} 和 {CUTOFF_HEAVY:.5f}。表中差值以未配平的升力系数计算。</p>
    {table(("构型","来源","C<sub>L</sub>","C<sub>D,p</sub>","L/D<sub>p</sub>","与名义差值","与重载差值"),exact45)}
    <h2>整机 CFD 结果</h2>
    {table(("构型","Ma","机体迎角","C<sub>L</sub>","C<sub>D,p</sub>","L/D<sub>p</sub>","C<sub>m</sub>"),rows)}
    <p>巡航采用 HLLC Euler，低速采用 FDS 不可压 Euler。两者均为无黏筛选。L/D<sub>p</sub> 只计压力阻力。低速 C<sub>L</sub> 反映洁净构型的无黏升力，实际分离、失速和地面效应需要其他证据。判据以残差下降至少两个数量级和末 30 步升阻系数跨度不超过 0.0003 为准。</p>
    {table(("未通过收敛判据的构型","Ma","机体迎角","末 30 步 C<sub>L</sub> 跨度"),unstable) if unstable else ""}
    {updated_table}
    <h2>整机 CFD 非支配构型</h2>
    {table(("构型","巡航平均 L/D<sub>p</sub>","巡航平均 C<sub>L</sub>","低速平均 C<sub>L</sub>"),direct_rows)}
    <h2>网格对比</h2>
    <p>下表列出疏网格减去原研究网格的差值。两种网格分别统计。</p>
    {table(("构型","Ma","机体迎角","ΔC<sub>L</sub>","ΔC<sub>D,p</sub>"),discrepancies)}
    <p><a href="cfd-polars.csv">气动数据 CSV</a> · <a href="predicted-pareto.csv">预测非支配点</a> · <a href="search-initial.json">首轮搜索记录</a></p>
    """
    doc='''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>主翼安装角受限的巡航与低速气动优化</title>
    <style>body{max-width:1100px;margin:40px auto;padding:0 20px;font:16px/1.6 "Source Sans 3","Microsoft YaHei",sans-serif;color:#203144} h1{font-size:31px} h2{font-size:21px;margin-top:32px} table{border-collapse:collapse;width:100%;font-size:14px} th,td{text-align:right;border-bottom:1px solid #d4dfeb;padding:6px 10px} th:first-child,td:first-child{text-align:left} th{background:#e8f0f6} img{max-width:100%;display:block;margin:18px auto} a{color:#1f6784} p{max-width:970px}</style>
    <body>'''+body+"</body></html>"
    (HERE/"optimization-report.html").write_text(doc,encoding="utf-8")
    print(status)

if __name__=="__main__":
    render()

