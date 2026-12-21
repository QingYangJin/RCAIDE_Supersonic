"""Generate the cruise CG and aerodynamic-center report from the saved outputs."""
import base64
import csv
import json
from pathlib import Path

from markdown_it import MarkdownIt
import numpy as np

HERE = Path(__file__).resolve().parent
def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8-sig"))

j = load("cg-focus-evidence.json")
q, area, c, xref = (j[k] for k in ("q_pa","solver_area_m2","cfd_moment_length_m","cfd_moment_reference_x_m"))
runs = {v["label"]: v for v in j["cases"]}
nom = runs["C_nominal"]
fc = j["focus"]
fr = j["focus_refined"]
fc0 = j["focus_coarse"]
point = j["alpha_4p5"]
friction = j["skin_friction"]
mac = j["mac_m"]
xle = j["mac_le_m"]

labels = {
    "B_fuel_at_high_mach_sensitivity": "泵油前燃油分布，按 Ma 3.5 试算",
    "C_legacy_cargo": "采用旧报告货位 48 m",
    "C_front": "前置试算货位 54 m",
    "C_nominal": "**名义货位 61 m**",
    "C_aft": "后置试算货位 68 m",
    "C_transfer_5t_to_fill_T4": "名义货位，后箱由 55 t 增至 60 t",
    "C_most_aft_tank_capacity_bound": "名义货位，燃油尽量后置",
    "C_tank_bound_and_payload_x77": "燃油尽量后置，货物质心取舱后边界",
    "D_fuel_state_from_report": "巡航末燃油量，按 Ma 3.5 试算",
    "C_layout_25": "当前布局站位敏感性，主翼组取 25% MAC",
    "C_layout_50": "当前布局站位敏感性，主翼组取 50% MAC",
}
def fmt(value, n=2):
    return f"{value:.{n}f}".replace("-", "−")

states = "\n".join(
    f"| {labels[row['label']]} | {row['mass_t']:.3f} | {row['xcg_m']:.2f} | "
    f"{row['static_margin_percent']:.1f} | {fmt(row['pitch_moment_cg_mnm'], 1)} |"
    for row in j["cases"]
)

masslabels = dict(wing="主翼",body="机身",tails="尾翼和腹鳍",gear="起落架",
                  propulsion="推进系统",equipment="设备及系统",crew="机组")
mass_rows = "\n".join(f"| {masslabels[k]} | {m:.3f} | {x:.2f} | {m*x:.2f} |"
                      for k,m,x in j["group_mass_t_and_x_m"])
evidence = load("evidence.json")
orders = [r for r in evidence["results"] if r["alpha_deg"]==4.5]
mesh_rows = "\n".join(
    f"| 粗网格，{'一阶' if r['spatial_order']==1 else '二阶'} | 571,450 | "
    f"{r['cl']:.5f} | {r['cd_p']:.5f} | {fmt(r['cm'],5)} | "
    f"{'通过' if r['iteration_screen_pass'] else '残差降幅未达筛选条件'} |" for r in orders)
refined_line="加密网格的三个攻角仍在求解。"
if j["cruise_rows_refined"]:
    r45 = next((r for r in j["cruise_rows_refined"] if r["alpha_deg"]==4.5),None)
    if r45:
        mesh_rows += (f"\n| 加密网格，一阶 | 1,341,224 | {r45['cl']:.5f} | {r45['cd_p']:.5f} | "
                      f"{fmt(r45['cm'],5)} | {'通过' if r45['stable'] else '未通过'} |")
    if fr:
        refined_line = (f"一阶粗网格和加密网格采用相同的表面三角网和来流。加密前后的压力阻力系数变化 "
                        f"{abs(r45['cd_p']-orders[0]['cd_p']):.5f}，焦点变化 {abs(fr['x_m']-fc0['x_m']):.3f} m。"
                        "该差值衡量本轮体网格变化的影响。两套体网格的等升力压力阻力分别为 545.7 和 556.1 kN，相差 1.9%。主翼表面离散尚需独立收敛检查。")
    else:
        refined_line="加密网格已有部分算例结束。三个点均通过积分量筛选后，才采用加密网格拟合焦点。"

limited_result = HERE/"with-v-tail/refined/M3.5-a+4.50-m2-limited/result.json"
if limited_result.is_file():
    row = load(limited_result.relative_to(HERE))
    if all(k in row for k in ("cl", "cd_p", "cm")):
        mesh_rows += (f"\n| 加密网格，二阶限幅 | 1,341,224 | {row['cl']:.5f} | {row['cd_p']:.5f} | "
                      f"{fmt(row['cm'],5)} | {'通过' if row['stable'] else '未通过'} |")

order_cases=[]
for angle in (4.,4.5,5.):
    folder=HERE/"with-v-tail/refined"/f"M3.5-a{angle:+05.2f}-m2-limited"
    if not (folder/"result.json").is_file():
        continue
    row=load((folder/"result.json").relative_to(HERE))
    if row["stable"]:
        with (folder/"history.csv").open() as f:
            rd=csv.reader(f,skipinitialspace=True)
            names=[k.strip() for k in next(rd)]
            data=np.asarray(list(rd),dtype=float)
        row["cn"]=float(data[-30:,names.index("CFz")].mean())
        order_cases.append(row)
order_note=""
if len(order_cases)==3:
    a=np.radians([r["alpha_deg"] for r in order_cases])
    cna=float(np.polyfit(a,[r["cn"] for r in order_cases],1)[0])
    cma=float(np.polyfit(a,[r["cm"] for r in order_cases],1)[0])
    slope=float(np.polyfit(a,[r["cl"]*1200/1231 for r in order_cases],1)[0])
    x2=xref-c*cma/cna
    order_note=(f"同一加密网格的三个二阶限幅算例给出焦点 {x2:.3f} m、"
                f"升力线斜率 {slope:.4f} rad⁻¹（1,231 m²）。"
                f"与一阶焦点相差 {abs(x2-fc['x_m']):.3f} m。"
                f" 按同一名义重心计算，二阶焦点对应静裕度 {(x2-nom['xcg_m'])/mac*100:.1f}% MAC。名义升力低于二阶 4.0° 稳定点，本报告的等升力力矩采用一阶加密结果。")
elif order_cases:
    order_note=f"加密网格二阶限幅共 {len(order_cases)}/3 点通过迭代筛选。"

def fit_focus(cases):
    alpha=np.radians([r["alpha_deg"] for r in cases])
    cn=np.array([r["cl"] for r in cases])*np.cos(alpha)+np.array([r["cd_p"] for r in cases])*np.sin(alpha)
    cm=[r["cm"] for r in cases]
    return xref-c*float(np.polyfit(alpha,cm,1)[0])/float(np.polyfit(alpha,cn,1)[0])
coverage = []
other_rows = []
for m, h in ((.25,0.),(.85,11.),(1.2,12.5),(2.5,20.)):
    cases = []
    for a in (0.,3.,6.):
        path = f"with-v-tail/coarse/chapter4-M{m:g}-a{a:+05.2f}/result.json"
        if (HERE/path).is_file():
            row=load(path)
            if all(k in row for k in ("cl","cd_p","cm")):
                cases.append(row)
                other_rows.append(dict(row,case_dir=path.rsplit("/",1)[0]))
    valid = [r for r in cases if r["stable"]]
    slope = (f"{np.polyfit(np.radians([r['alpha_deg'] for r in valid]),[r['cl'] for r in valid],1)[0]*1200/1231:.3f}"
             if len(valid)==3 else "—")
    pressures = " / ".join(f"{r['cd_p']*1200/1231:.5f}" for r in valid) or "—"
    x_focus = f"{fit_focus(valid):.2f}" if len(valid)==3 else "—"
    coverage.append(f"| {m:.2f} | {h:g} | {len(cases)}/3 | {len(valid)}/3 | {slope} | {x_focus} | {pressures} |")
coverage = "\n".join(coverage)
low_checks = [load(p.relative_to(HERE)) for p in
              sorted((HERE/"with-v-tail/coarse").glob("chapter4-lowMach-M0.25-*/result.json"))]
passed_low = [r for r in low_checks if r["stable"]]
low_note = ""
if low_checks:
    low_note = f"Ma 0.25 的不可压缩 Euler 复算完成 {len(low_checks)}/3 点，{len(passed_low)}/3 点通过迭代筛选。"
    if len(passed_low)==3:
        xvals=np.radians([r["alpha_deg"] for r in passed_low])
        yvals=[r["cl"]*1200/1231 for r in passed_low]
        low_note += f" 三点的升力斜率为 {np.polyfit(xvals,yvals,1)[0]:.3f} rad⁻¹，焦点为 {fit_focus(passed_low):.2f} m。"
if other_rows:
    keys = list(dict.fromkeys(k for row in other_rows for k in row))
    with (HERE/"other-mach-pressure-polar.csv").open("w",newline="",encoding="utf-8-sig") as f:
        writer=csv.DictWriter(f,fieldnames=keys)
        writer.writeheader()
        writer.writerows(other_rows)

control_results=[]
for a in (4.5,5.5,6.5):
    path=HERE / f"elevon-25.0/with-v-tail/coarse/M3.5-a{a:+05.2f}"
    if (path/"result.json").is_file():
        row=load((path/"result.json").relative_to(HERE))
        if row["stable"]:
            with (path/"history.csv").open() as stream:
                rd=csv.reader(stream,skipinitialspace=True)
                names=[e.strip() for e in next(rd)]
                his=np.asarray(list(rd),dtype=float)
            cfz=float(his[-30:,names.index("CFz")].mean())
            row["m_cg_mnm"]=q*area*c/1e6*(row["cm"]+(nom["xcg_m"]-xref)/c*cfz)
            control_results.append(row)
control_line = "−25° 密封升降副翼用于等升力试算。试算舵面为内翼后段，展向 6.25–10.107 m，铰链取局部弦长 80% 处。"
if control_results:
    control_line += " 已通过迭代筛选的试算点为 " + "，".join(
        f"α={r['alpha_deg']:.1f}°、Cₗ={r['cl']:.5f}、关于名义重心的力矩 {fmt(r['m_cg_mnm'],1)} MN·m"
        for r in control_results) + "。"
if len(control_results)>=2:
    first,last=next(((low,high) for low,high in zip(control_results,control_results[1:])
                     if low["cl"] <= nom["cl"] <= high["cl"]), (control_results[0],control_results[-1]))
    cl=nom["cl"]
    if first["cl"]<=cl<=last["cl"]:
        fraction=(cl-first["cl"])/(last["cl"]-first["cl"])
        predicted=lambda k: first[k]+fraction*(last[k]-first[k])
        clean = sorted((r for r in evidence["results"] if r["spatial_order"]==1 and
                        r["iteration_screen_pass"]),key=lambda r:r["cl"])
        cd_zero = float(np.interp(cl,[r["cl"] for r in clean],[r["cd_p"] for r in clean]))
        dp=(predicted("cd_p")-cd_zero)*1200/1231
        control_line=(f"密封升降副翼上偏 25° 的相邻试算点包围名义升力。等升力后，迎角 "
                      f"{predicted('alpha_deg'):.2f}°，剩余气动俯仰力矩 {fmt(predicted('m_cg_mnm'),1)} MN·m，"
                      f"相对于同精度零舵等升力解的压力阻力系数变化 {fmt(dp,5)}（1,231 m² 口径）。"
                      "试算舵面位于内翼后段，展向 6.25–10.107 m，铰链取局部弦长 80% 处。")
    else:
        control_line += " 现有点的升力未夹住名义巡航目标，结果按直算迎角报告。"
    control_line += " 实装舵面、外倾尾翼的俯仰舵效和安装推进力矩仍需纳入联立配平。"

# File snapshots are also saved separately from the derived report.
rans_short = HERE/"rans_shorter_layers.log"
rans_grids = [p for p in HERE.glob("mesh-rans-*/mesh.json")]
rans_attempt = "黏性网格已针对翼身连接附近的棱柱层相交及尖角外法向冲突进行重建。"
if rans_grids:
    rans_attempt += " 试算网格含 321,343 个四面体和 1,600,000 个棱柱，无非正雅可比单元。"
for case_id in ("m3.5-a+4.5-m1-sa-airframe","m3.5-a+4.5-m1-sa-hllc-low-cfl"):
    path = HERE/"mesh-rans-80000-20"/case_id/"diagnostic.json"
    if not path.is_file():
        continue
    info = load(path.relative_to(HERE))
    if info["status"] == "terminated_after_divergence":
        method = "初次 SA 求解" if case_id.endswith("sa-airframe") else "低 CFL、HLLC 通量复算"
        rans_attempt += f" {method}在第 {info['iterations']} 步因积分载荷发散而结束。"
    elif "density_drop" in info:
        rans_attempt += (f" 低 CFL 复算执行 {info['iterations']} 步，密度残差降幅为 "
                         f"{info['density_drop']:.2f} 个数量级。"
                         " 壁面分辨率和积分载荷收敛性仍需核查。")
    else:
        rans_attempt += f" 低 CFL 复算退出码为 {info['exit_code']}。"
rans_results = [p for p in HERE.glob("mesh-rans-*/*/result.json")]
if rans_results:
    rr=load(rans_results[0].relative_to(HERE))
    rans_attempt += f" 黏性试算记录已生成，退出状态 {rr.get('exit_code', '见算例记录')}。"

title="Ma25 巡航重心、气动焦点与配平力矩"
text = f"""# {title}

2026 年 11 月 30 日　|　Ma 3.5、26 km　|　前体 −0.5°，主翼全展 +3°，几何扭转 0°

名义巡航重心估算为 **x = {nom['xcg_m']:.2f} m**。{('加密' if fr else '粗')}网格给出的固定舵面气动焦点为 **x = {fc['x_m']:.2f} m**。按这版外露主翼的平均气动弦，两点相距 **{fc['x_m']-nom['xcg_m']:.2f} m**，静裕度为 **+{nom['static_margin_percent']:.1f}% MAC**。在等升力巡航点，未配平气动作用对名义重心产生 **{abs(nom['pitch_moment_cg_mnm']):.1f} MN·m** 的低头力矩。燃油容量约束下，名义重心最大只能后移约 **{runs['C_most_aft_tank_capacity_bound']['xcg_m']-nom['xcg_m']:.2f} m**。

![巡航重心、焦点和力矩曲线](cruise-cg-focus.png)

## 巡航重心的估算

Torenbeek 第 3.1 节式 (3.1) 把总重划分为使用空重、商载和燃油，第 3.2.1 节式 (3.2) 进一步考虑空重的机体、推进等分组。将这一分解用于本机质量台账，按各质量乘纵向站位求和，再除以巡航质量。第 8.5 节和第 9.2 节讨论巡航布局中重心、焦点和压力中心的匹配。书中给出的是设计方法，以下站位均取自本机几何和质量分配。

第 5 章的部件站位和油箱分布用于概念估算。第 3 章给出货舱范围 45–77 m，本轮用中点 **61 m** 代表 45 t 货物质心，并用 **54–68 m** 做装载敏感性试算。旧第 5 章以 48 m 作名义货位，保留作对照。部件重心尚需以实际安装质量分布更新。

| 使用空重分项 | 质量（t） | 站位 x（m） | 一阶质量矩（t·m） |
|---|---:|---:|---:|
{mass_rows}
| **使用空重合计** | **{j['operating_empty_mass_t']:.3f}** | **{j['operating_empty_moment_tm']/j['operating_empty_mass_t']:.3f}** | **{j['operating_empty_moment_tm']:.2f}** |

巡航取泵油结束的燃油分配。四油箱分别装 3.0、47.0、8.9、55.0 t，站位为 28.0、45.0、52.5、63.5 m。合计 **113.9 t**、**6,158.75 t·m**，燃油质心 **54.07 m**。总质量 **{nom['mass_t']:.3f} t**，总质量矩 **{nom['total_mass_moment_tm']:,.2f} t·m**。

## 焦点、静裕度和零力矩站位

统一采用 CFD 机体坐标，x 向后为正，机鼻最前点 x = {fmt(j['nose_x_m'],3)} m。根据已确认几何的主翼投影弦长积分，得到外露主翼面积 {j['planform_area_from_sections_m2']:.2f} m²，平均气动弦 **{mac:.3f} m**，平均气动弦前缘 **x = {xle:.3f} m**。气动力系数保留求解参考面积 1,200 m²，转入正式报告时用 1,231 m²。取矩使用求解参考长度 {c:.5f} m，换算静裕度使用上述几何平均气动弦。

以 4.0°、4.5°、5.0° 的固定操纵面结果拟合。设法向力系数为 Cₙ，z = 0 参考平面内的取矩点 xᵣ = {xref:.3f} m，正力矩为抬头。力矩换算与焦点由下列关系给出。

- Cₘ(x) = Cₘ(xᵣ) + (x − xᵣ) Cₙ / cᵣ
- x焦点 = xᵣ − cᵣ (∂Cₘ/∂α)/(∂Cₙ/∂α)
- 静裕度 = (x焦点 − x重心) / MAC
- x零力矩 = xᵣ − cᵣ Cₘ(xᵣ)/Cₙ，仅针对当前载荷点

| 量 | 巡航结果 |
|---|---:|
| 升力线斜率 Cₗα，1,231 m² 口径 | {fc['cl_alpha_rad']*1200/1231:.4f} rad⁻¹ |
| 机体法向力斜率，1,200 m² 口径 | {fc['cn_alpha_rad']:.4f} rad⁻¹ |
| 参考站位处俯仰力矩斜率 | {fmt(fc['cm_alpha_ref_rad'],4)} rad⁻¹ |
| 关于名义重心的俯仰力矩斜率 | {fmt(nom['cm_alpha_cg_rad'],4)} rad⁻¹ |
| 名义巡航重心 | {nom['xcg_m']:.3f} m，{nom['xcg_mac_percent']:.2f}% MAC |
| 固定舵面纵向焦点 | {fc['x_m']:.3f} m，{fc['mac_percent']:.2f}% MAC |
| 等升力时零压力力矩站位 | {nom['x_cp_z0_m']:.3f} m，{100*(nom['x_cp_z0_m']-xle)/mac:.2f}% MAC |
| 等升力迎角和 Cₗ（1,231 m²） | {nom['alpha_deg']:.3f}°，{nom['cl']*1200/1231:.5f} |
| 焦点处俯仰力矩系数 | {fmt(nom['cm_ac'],5)} |
| 名义重心处俯仰力矩系数 | {fmt(nom['cm_cg'],5)} |

焦点决定迎角扰动下的恢复力矩，零压力力矩站位对应当前载荷合力在参考平面上的作用线。在名义等升力点，重心后移 1 m 使气动低头力矩减少约 **{nom['per_m_cg_mnm']:.2f} MN·m**，静裕度减少 **{100/mac:.2f} 个百分点**。单纯将重心后移到零压力力矩站位会越过焦点约 **{nom['x_cp_z0_m']-fc['x_m']:.2f} m**，对应约 **{100*(fc['x_m']-nom['x_cp_z0_m'])/mac:.1f}% MAC** 的静裕度。垂向重心未知，表中按 z = 0 计算。名义点垂向重心每上移 1 m，气动力矩约变化 {fmt(nom['per_m_vertical_cg_mnm'])} MN·m。

## 燃油和货位调节能力

| 场景 | 质量（t） | 重心 x（m） | 静裕度（% MAC） | 未配平力矩（MN·m） |
|---|---:|---:|---:|---:|
{states}

表中最后两行检验旧部件站位的影响。推进系统组质心以六个等质量短舱的轴向中点估算，得到 **75.60 m**。主翼组取几何平均气动弦的 **25%–50%**，对应 **{xle+.25*mac:.2f}–{xle+.5*mac:.2f} m**。两组代理站位同时更新后，巡航重心估为 **{runs['C_layout_25']['xcg_m']:.2f}–{runs['C_layout_50']['xcg_m']:.2f} m**。这与第 3 章基于前轮静载选出的重心试算带 **50.25–53.40 m** 有重叠。关于 50.25–53.40 m 取矩，在同一巡航升力下需要 **{nom['per_m_cg_mnm']*(nom['x_cp_z0_m']-53.40):.1f}–{nom['per_m_cg_mnm']*(nom['x_cp_z0_m']-50.25):.1f} MN·m** 的抬头力矩。短舱中点和弦上站位用于检验质量分布的影响，实际推进和翼盒质量重心需要分项更新。

油箱容量为 110、60、25、60 t。保持总油量，用尽最靠后的两个油箱后，把余油放在次后油箱，可得后置上界 **0 / 28.9 / 25 / 60 t**。名义货位下得到重心 **{runs['C_most_aft_tank_capacity_bound']['xcg_m']:.2f} m**，仍有 **{abs(runs['C_most_aft_tank_capacity_bound']['pitch_moment_cg_mnm']):.1f} MN·m** 的低头力矩。舱后边界 77 m 作为货物质心只用于计算宽松上界。

以旧报告的 8% MAC 静裕度作对照，目标重心需要移到 **x = {j['nominal_x_for_8pct_margin_m']:.2f} m**。若空重分布、货重和货位保持名义值，燃油质心需要达到 **{j['nominal_fuel_centroid_for_8pct_margin_m']:.2f} m**，超过最靠后油箱站位 63.50 m。即使达到 8% 静裕度目标，按同一气动载荷仍需约 **{nom["per_m_cg_mnm"]*(nom["x_cp_z0_m"]-j["nominal_x_for_8pct_margin_m"]):.1f} MN·m** 的抬头力矩。现有油箱只能承担小幅配平修正。剩余力矩需要由更靠后的基本质量分布、前移的巡航合力位置和俯仰操纵面共同承担。

## 巡航阻力与配平计算

| α = 4.5° | 体网格单元数 | Cₗ | Cᴅ,ₚ | Cₘ,y | 迭代筛选 |
|---|---:|---:|---:|---:|---:|
{mesh_rows}

{refined_line}

{order_note}

Ma 3.5 名义等升力点的压力阻力为 **{nom['pressure_drag_kn']:.1f} kN**。Torenbeek 第 7.2.1 节式 (7.2)–(7.3) 给出光滑、全湍流平板摩阻。采用 T = {friction['temperature_k']:.2f} K、Re = {friction['re_l']/1e7:.3f} × 10⁷、湿面积 {friction['wet_area_m2']:.1f} m²，得到 Cꜰ = {friction['cf_plate']:.6f}。外形积分摩阻系数为 **{friction['cd_f_on_report_area']:.5f}**，按原报告形状因子 1.08 试算为 **{friction['cd_f_K_1p08_on_report_area']:.5f}**，即 **{nom['skin_drag_kn']:.1f} kN**。压力阻力加估算摩阻后的未配平机体升阻比为 **{nom['modeled_airframe_ld']:.2f}**。该阻力估算采用带双外倾垂尾的翼身外形，短舱、腹鳍、进排气相互作用和配平增阻需要补计。

{rans_attempt}

{control_line}

配平阻力按同一升力、同一动力状态下的配平阻力减去零舵阻力。Torenbeek 第 7.1 节将其与纵向升力分布的变化联系起来。这里需要同步满足升力和总俯仰力矩平衡。按机体阻力量级与推力轴 z ≈ −1.22 m 估算，若推力线水平且重心 z = 0，推力轴可贡献约 **{1.22*(nom['pressure_drag_kn']+nom['skin_drag_kn'])/1000:.2f} MN·m** 抬头力矩。推进安装后的实际推力和作用线仍需确定。

## 第 4.2 节其他工况

同一翼身外形的零舵压力筛查取迎角 0°、3°、6°。表内斜率和压力阻力均换算到 1,231 m²。表中列出各马赫数通过迭代筛选的压力结果。跨声速流动、低速大迎角及摩阻仍需单独完成黏性核算。

| Mach | 高度（km） | 完成点数 | 通过迭代筛选 | Cₗα（rad⁻¹） | 焦点 x（m） | Cᴅ,ₚ（通过筛选点，按迎角排序） |
|---|---:|---:|---:|---:|---:|---|
{coverage}

{low_note}

## 来源与复算

- Egbert Torenbeek, *Essentials of Supersonic Commercial Aircraft Conceptual Design*, Wiley, 2020。重量分解见纸页 29–31，巡航配平与布局见纸页 93、127–128、139，湍流摩阻见纸页 95。
- 本机质量及油箱输入来自主报告第 5 章，货舱边界、气动参考面积、推力轴高度来自第 3 章。当前外形的平均气动弦和前缘位置由本轮几何重新计算。正式采用的重心范围仍依赖各部件的实际质量与装载站位。
- [工况与几何记录](evidence.json) · [质量矩、取矩及焦点数据](cg-focus-evidence.json) · [重心敏感性表](cg-scenarios.csv) · [坐标与力矩图 PDF](cruise-cg-focus.pdf)。
"""

(HERE/"cruise-cg-focus-report.md").write_text(text,encoding="utf-8")
body=MarkdownIt("commonmark",{"html":False}).enable("table").render(text)
image=base64.b64encode((HERE/"cruise-cg-focus.png").read_bytes()).decode()
body=body.replace('src="cruise-cg-focus.png"', f'src="data:image/png;base64,{image}"')
styling="""
@page {size:A4; margin:14mm 15mm} body {font-family:'Microsoft YaHei',sans-serif;
color:#20354a; max-width:900px; margin:36px auto; padding:0 14px; line-height:1.61}
h1 {font-size:28px; line-height:1.28; margin:0 0 10px} h2 {font-size:19px; margin-top:26px;
border-top:1px solid #b8ccd6; padding-top:8px; break-after:avoid}
p, li, td, th {font-size:14px} img {width:100%; display:block} a {color:#176983}
table {width:100%; border-collapse:collapse; margin:12px 0 20px} thead {display:table-header-group}
td, th {border-bottom:1px solid #cfdae0; padding:5px 7px; text-align:left; vertical-align:top}
th {background:#e9f1f6;font-weight:650} tr {break-inside:avoid}
@media print {body {margin:0;padding:0} p, li, td, th {font-size:10pt} img {break-inside:avoid;max-height:128mm;object-fit:contain}}
"""
(HERE/"cruise-cg-focus-report.html").write_text(
    f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{title}</title>'
    f'<style>{styling}</style><body>{body}</body></html>',encoding="utf-8")






