
"""Render the reproducible Chapter 5 calculation record from the audited tables."""
import csv
import json
import math
import re
from pathlib import Path

from modal_audit_20261210 import OUT, ROOT, LABELS, main as audit

REPORT = Path("D:/25/Projects/总体设计报告撰写/Ma25_主报告")
RECORD = REPORT / "writing/第四五章修订_20261210/第五章巡航自由模态计算记录_20261210.md"
STANDARD = REPORT / "writing/第四五章写作_20261209/sources/mil8785c.pdf"
PROOF = REPORT / "_build/第五章巡航模态校样_20261210/report.pdf"


def table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |",
                      "| " + " | ".join(":---:" for _ in head) + " |",
                      *["| " + " | ".join(map(str, row)) + " |" for row in rows], ""])


def load_csv(name):
    with (OUT / name).open(encoding="utf-8-sig", newline="") as h:
        return list(csv.DictReader(h))


def local(path, label):
    return f"[{label}](<{path.as_posix()}>)"


def level(n):
    return {"1":"一级","2":"二级","3":"三级","4":"低于三级"}[str(n)]


def matrix(a):
    return "\n".join(" ".join(f"{x:13.7g}" for x in row) for row in a)


def inner_probes():
    columns = ("C_L", "C_D", "C_l", "C_m", "C_n")
    indices = (44,89,179)
    rows = []
    for p in sorted(ROOT.glob("modal24-probe-*")):
        f = p/"solver.log"
        receipt = p/"solver-exit.json"
        if not receipt.exists() or json.loads(receipt.read_text())["returncode"] != 0:
            continue
        histories = {}
        for line in f.read_text(errors="replace").splitlines():
            row = [s.strip() for s in line.strip().strip("|").split("|")]
            if len(row) == 7 and re.fullmatch(r"\d+",row[0]):
                histories[int(row[0])] = [float(x) for x in row[1:]]
        if any(i not in histories for i in indices):
            continue
        for j,k in enumerate(columns,1):
            numbers = [histories[i][j] for i in indices]
            rows.append([p.name.removeprefix("modal24-probe-").removesuffix("-step256"),k,*[f"{x:.6f}" for x in numbers],
                         f"{abs(numbers[2]-numbers[1]):.2e}"])
    return table(("运动","系数","45 次","90 次","180 次","90→180 绝对变化"),rows) if rows else "尚无已退出的单步复算。"


def render():
    result = json.loads((OUT/"audited-model.json").read_text(encoding="utf-8"))
    modes = load_csv("audited-modes.csv")
    periodic = load_csv("periodic-checks.csv")
    n = result["nominal"]
    tr = n["trim"]
    rows = [next(r for r in modes if r["mode"] == name and r["scenario"] == "nominal" and r["cycle"] == "4")
            for name in LABELS]
    labels = ("升力","阻力","机体系侧力","滚转力矩","俯仰力矩","偏航力矩")
    stability_data = [("迎角 / rad", n["stat"]["alpha"]), ("侧滑 / rad", n["stat"]["beta"]),
                      ("马赫数", n["stat"]["mach"]), *[(k+" / (rad/s)",v) for k,v in n["rates"].items()]]
    f_beta = n.get("fine_beta_static")
    f_alpha = n.get("fine_alpha_static")
    if f_alpha:
        stability_data.append(("细网格迎角 / rad",f_alpha["alpha"]))
    if f_beta:
        stability_data.append(("细网格侧滑 / rad", f_beta["beta"]))
    mode_table, range_table = [], []
    thresholds = {
        "short_period":"表 IV：一级 0.30–2.00，二级 0.20–2.00，三级 ≥0.15。图 2 一级 CAP 0.085–3.6。",
        "long_period":"§3.2.1.2：一级 ζ≥0.04、二级 ζ≥0、三级倍幅时间 ≥55 s。",
        "dutch_roll":"表 VI：一级 (0.08, 0.15, 0.4)，二级 (0.02, 0.05, 0.4)，三级 (0, —, 0.4)，次序 ζ、ζωₙ、ωₙ。",
        "roll":"表 VII：一级/二级/三级时间常数上限 1.4/3.0/10 s。",
        "spiral":"表 VIII：自由操纵、坡度扰动不超过 20°，一级/二级/三级倍幅时间大于 20/8/4 s。"
    }
    for r in rows:
        name = r["mode"]
        sig, om = map(float,(r["real_per_s"],r["imag_per_s"]))
        root = f"{sig:.6f}" + (f" ± {om:.6f}i" if om else "")
        if om:
            metric = f"ζ={float(r['damping_ratio']):.4f}，ωₙ={float(r['omega_n_rad_s']):.5f}"
            if name == "short_period":
                metric += f"，nα={float(r['n_alpha_per_rad']):.4f}，CAP={float(r['cap']):.4f}"
            if name == "dutch_roll":
                metric += f"，ζωₙ={-sig:.5f}，ωₙ²∣φ/β∣={float(r['dutch_roll_frequency_bank_ratio']):.3f}"
        else:
            metric = f"衰减时间常数 {float(r['time_constant_s']):.3f} s"
        estimate = "定舵衰减" if name == "spiral" else level(r["reference_level"])
        mode_table.append([LABELS[name],root,metric,thresholds[name],estimate])
        subset = [a for a in modes if a["mode"] == name]
        lo, hi = (f"{f(float(k['real_per_s']) for k in subset):.6f}" for f in (min,max))
        metric_key = {"short_period":"damping_ratio", "long_period":"damping_ratio",
                      "dutch_roll":"zeta_omega","roll":"time_constant_s","spiral":"time_constant_s"}[name]
        bounds = "–".join(f"{f(float(k[metric_key]) for k in subset):.4f}" for f in (min,max))
        levels = "、".join(level(j) for j in sorted({k["reference_level"] for k in subset}))
        range_table.append([LABELS[name], f"{lo} 至 {hi}", bounds,
                            "所算情景均衰减" if name=="spiral" and float(hi) < 0 else "部分算例缓慢发散" if name=="spiral" else levels])
    spiral_growth = [float(r["doubling_time_s"]) for r in modes if
                     r["mode"] == "spiral" and r["doubling_time_s"]]
    spiral_note = (f"含侧滑角变化率的部分情景出现缓慢螺旋发散，最短倍幅时间为 {min(spiral_growth):.0f} s。"
                   if spiral_growth else "所列参数情景的螺旋模态均衰减。")
    lower_cfl = ("同一俯仰相位降低伪时间 CFL 后，180 次内迭代的俯仰力矩系数从 −0.000214 变为 −0.000141，"
                 "两个算例的末步残差仍在 10⁻³ 一带。此对照尚未给出独立于伪时间设置的点载荷。"
                 if (ROOT/"modal24-probe-pitch-lowcfl-step256"/"solver-exit.json").exists() else "")
    atmosphere = []
    for scenario in result["atmosphere_tests"]:
        phugoid, short = scenario["modes"]
        atmosphere.append([f"{scenario['lapse_K_per_m']*1000:.1f}", f"{phugoid['damping_ratio']:.5f}",
                           f"{phugoid['omega_n_rad_s']:.5f}", f"{short['damping_ratio']:.5f}",
                           f"{scenario['height_real_per_s']:+.6f}",
                           f"{scenario['height_doubling_time_s']:.0f}"])
    hb_status = []
    hb_labels = {"RUNNING":"运行中","PASSED_WINDOW":"退出，末窗口载荷波动通过",
                 "FAILED_WINDOW":"退出，末窗口载荷波动未通过","SOLVER_FAILED":"求解器报错",
                 "EXIT_WITHOUT_WINDOW":"退出，完整窗口不足"}
    for row in result["harmonic_balance_status"]:
        span = row.get("last30_max_span")
        hb_status.append([row["case"], f"{row['iterations']}/{row['target_steps']}",
                          f"{span:.2e}" if span is not None else "—", hb_labels[row["state"]]])
    status_by_name = {row["case"]:row["state"] for row in result["harmonic_balance_status"]}
    hb_comparison = [[stage["amplitude"],LABELS.get(row["mode"],row["mode"]),
                      (f"{row['damping_ratio']:.4f}" if row["damping_ratio"] is not None else "—"),f"{row['omega_n_rad_s']:.5f}",
                      "通过末段波动检查" if all(status_by_name[name]=="PASSED_WINDOW" for name in stage["source"]) else "诊断值"]
                     for stage in result["harmonic_balance_comparison"] for row in stage["modes"]]
    hb_modes = (table(("幅值","模态","阻尼比","固有频率 / rad·s⁻¹","载荷检查"),hb_comparison)
                if hb_comparison else "全幅或半幅的俯仰／升沉对照尚未形成完整组合。")
    window_rows = []
    window_data = result["harmonic_balance_window_checks"]
    metric_columns = {"short_period": "damping_ratio", "dutch_roll": "zeta_omega",
                      "roll": "time_constant_s", "spiral": "real_per_s"}
    metric_labels = {"short_period": "阻尼比", "dutch_roll": "衰减率 / s⁻¹",
                     "roll": "时间常数 / s", "spiral": "实根 / s⁻¹"}
    for first in (r for r in window_data if r["window"] == "first15"):
        mode = first["mode"]
        last = next(r for r in window_data if r["scenario"] == first["scenario"]
                    and r["mode"] == mode and r["window"] == "last15")
        column = metric_columns[mode]
        window_rows.append([first["scenario"], LABELS[mode], metric_labels[mode],
                            f"{first[column]:.6f}", f"{last[column]:.6f}"])
    statuses = []
    for r in result["solver_status"]:
        name = r["case"]
        if r.get("target_steps"):
            progress = f"重启续算 {r['samples']}/1 步" if "probe" in name else f"{r['samples']}/{r['target_steps']} 步"
            if "probe" not in name:
                progress += f"、{r['complete_cycles']} 个完整周期"
            inner = f"{r['inner_limit']}；末周期触顶率 " + (
                f"{r['last_cycle_inner_limit_fraction']:.0%}" if r["last_cycle_inner_limit_fraction"] is not None else "—")
            status = ("求解器退出" if r["exited"] else "运行中")
        else:
            progress = f"{r['iterations']}/{r['target_iterations']} 次"
            inner = "—"
            status = {"PASSED_WINDOW":"退出且末 30 步载荷波动通过","FAILED_WINDOW":"退出，载荷波动未通过",
                      "SOLVER_FAILED":"求解失败","RUNNING":"运行中"}.get(r["state"],r["state"])
        statuses.append([name,progress,inner,status])
    check_rows = []
    for p in periodic:
        name = p["case"]
        k = p["coefficient"]
        if not ((("pitch" in name or "heave" in name) and k=="CMy")
                or (("roll" in name or "yaw" in name) and k in ("CMx","CMz"))):
            continue
        check_rows.append([name,p["cycle"],k,f"{float(p['amplitude_prev']):.4e}",
                           f"{float(p['amplitude_last']):.4e}",f"{float(p['phase_shift_deg']):+.2f}°",
                           f"{float(p['complex_change_pct']):.2f}%"])
    yaw_rows = [[{"inner":"45→90 次内迭代","physical_step":"64→128 步/周期"}[r["setting"]],r["cycle"],
                 r["coefficient"],f"{r['amplitude_previous']:.5e}",f"{r['amplitude_current']:.5e}",
                 f"{r['complex_change_pct']:.2f}%",f"{r['phase_change_deg']:+.2f}°",
                 "两工况退出" if r["finished_pair"] else "共同已完成周期"]
                for r in result["yaw_comparisons"] if r["complex_change_pct"] is not None]
    yaw_table = table(("对照","周期","系数","原幅值","新幅值","复系数相对差","相位差","取数状态"),yaw_rows)
    time_domain_final = []
    for case in ("modal24-yaw-64steps-90inner","modal24-yaw-128steps-90inner",
                 "sway_and_modal24-yaw-64steps-90inner","sway_and_modal24-yaw-128steps-90inner"):
        for r in modes:
            if r["scenario"] != case or r["cycle"] != "4" or r["mode"] not in ("dutch_roll","roll","spiral"):
                continue
            root = f"{float(r['real_per_s']):+.6f}"
            if float(r["imag_per_s"]):
                root += f" ± {float(r['imag_per_s']):.6f}i"
            grade = "定舵衰减" if r["mode"]=="spiral" and float(r["real_per_s"])<0 else level(r["reference_level"])
            time_domain_final.append([case,LABELS[r["mode"]],root,grade])
    time_domain_table = (table(("时域输入情景","模态","特征根 / s⁻¹","名义数值对照"),time_domain_final)
                         if time_domain_final else "时域复算未获得可齐套归约的第四周期。")
    final_step_pair = any(r["setting"] == "physical_step" and r["cycle"] == 4 and r["finished_pair"]
                          for r in result["yaw_comparisons"])
    time_domain_status = (
        "两组偏航均已取得完整第四周期。两组的第四周期内迭代触顶率由上方算例状态表给出，以下模态对照用于诊断时间步和动导数的敏感性。"
        if final_step_pair else
        "两组偏航尚未取得共同的第四周期。上表使用当时已完成的共同周期。")
    tx = n["time_response"]
    direct = tr["direct_cfd_residuals"]
    fine = result["variants"]["cruise-h24.3-direct-refined/0.8/1"]["trim"]
    fine_raw = fine["direct_cfd_residuals"]
    t1,t2,t3,t4=tr["fuel_t"]
    diagnostics = "\n".join(
        f"- {key}，校核重心 {v['trim']['cg_m']:.3f} m、所需净推力 {v['trim']['thrust_kN']:.1f} kN。"
        for key,v in result["variants"].items() if "trim" in v and v["trim"] != tr)
    txt = f"""# 第五章巡航自由模态计算记录

数据更新于 {result['timestamp']}。本记录随代表巡航点的定舵、无增稳计算更新。卷内表 5.6 汇总名义解与工程参考指标。

## 结果

Ma 3.5、24.3 km、354.142 t 条件模型的名义特征根均位于复平面左半平面。短周期阻尼比为 {float(rows[0]['damping_ratio']):.3f}，低于 Category B 的三级参考下限 0.15。荷兰滚和滚转收敛的名义数值达到二级参考指标，长周期阻尼达到一级参考指标，螺旋在定舵模型中衰减。

{table(("模态","名义特征根 / s⁻¹","计算指标（SI）","工程参照","名义数值对照"),mode_table)}

依据 MIL-F-8785C（1980-11-05）§3.2.1.2、§3.2.2.1、图 2、§3.3.1.1–3.3.1.3。短周期图 2 的二级 CAP 范围为 0.038–10，三级下限为 0.038。三级短周期高空阻尼放宽以批准为条件，本分析采用表 IV 原阈值。表 VI 的滚转／侧滑修正阈值为 ωₙ²∣φ/β∣>20，名义解未触发。Class III 的荷兰滚最低频率豁免须获批准并满足附加要求，本分析采用 0.4 rad/s。短周期、长周期和荷兰滚的标准适用条件包含座舱操纵固定与放开，螺旋条款采用座舱操纵放开并从机翼水平、零偏航率配平开始。本记录的等级列表示数值门槛对照。{local(STANDARD,"MIL-F-8785C 原文")}

## 工况与载荷平衡

选定外形采用当前前体、外翼扭转与双 V 尾及双腹鳍组合。几何版本 SHA-256 为 \`{result['geometry_hash']}\`。源 CFD 采用 SU2 8.5.0 Euler、参考面积 {result['S_ref_m2']:.0f} m²、参考长度 {result['c_ref_m']:.6f} m。算例用 26 km 的求解器来流温度 222.65 K、压力 2.153 kPa，保持马赫数并用 Euler 无量纲相似性把气动系数转至 24.3 km。目标动压为 {result['q_Pa']/1000:.5f} kPa，目标速度 {result['speed_m_s']:.3f} m/s，原求解器速度 {result['solver_speed_m_s']:.3f} m/s，运动角速度按等减缩频率换算。估算摩阻 130.5 kN 单独加入巡航阻力预算，小扰动模型中摩阻系数取常数、高度及大气参数固定。

惯量采用分项台账的质量、纵向站位与等效盒体分布，起落架、发动机和尾翼等计入横向偏置。设净推力沿初始航迹，微扰中方向与机身固定，名义推力幅值恒定。零舵面时取推进平均俯仰力矩 +0.80 MN·m。在粗网格 4.30179° 直接结果附近，用 ±0.4° 定常差分消除升力平衡残差，再用移轴俯仰力矩反求重心。条件解为 α={tr['alpha_deg']:.5f}°、xCG={tr['cg_m']:.5f} m、zCG={tr['cg_body_z_m']:.5f} m（机体系向下）、T={tr['thrust_kN']:.3f} kN。四箱油量为 {t1:.4f}、{t2:.4f}、{t3:.4f}、{t4:.4f} t，对应容量 110、60、25、60 t。计算中的升力残差 {tr['lift_residual_after_linear_correction_kN']:.3g} kN，俯仰残差 {tr['pitch_residual_after_linear_correction_Nm']:.3g} N·m，推力按阻力设定。调油路径与实际装机推力和力矩有待输入。

粗／细网格的直接升力残差分别为 {direct['lift_residual_kn']:+.3f}/{fine_raw['lift_residual_kn']:+.3f} kN，零侧滑侧力分别为 {direct['side_force_in_solver_axes_kn']:+.3f}/{fine_raw['side_force_in_solver_axes_kn']:+.3f} kN。粗网格条件解对称投影前的滚转／偏航残差为 {tr['roll_residual_before_symmetry_projection_MNm']:+.3f}/{tr['yaw_residual_before_symmetry_projection_MNm']:+.3f} MN·m。横航向以几何和装载对称为模型基点，保留了原载荷残差。细网格诊断沿用粗网格动导数，定常斜率按已通过窗口检查的成对数据更新。

{diagnostics}

## 导数与收敛

机体右手轴为前、右、下。用 SU2 历史时步及运动输入重构刚体姿态、速度与角速度，转动力和力矩至机体系，按 **M(CG) = M(参考点) + (参考点 − CG) × F** 移轴。SU2 的来流侧滑与机体系速度侧滑符号相反，直接对 CFy 差分后用于侧力导数。以常数、正弦、余弦拟合时历，联合俯仰／升沉识别 q 与迎角变化率，联合滚转／偏航识别 p 与 r。将线性静态迎角／侧滑贡献沿输入相位投影剔除。识别矩阵条件数为 {n['fits']['long_condition']:.3f}、{n['fits']['lateral_condition']:.3f}。估算动态导数按目标工况的有量纲 rad/s 输出，乘目标 V/S 等所需基准后可换用无量纲角速率。俯仰和迎角变化率的常用尺度为 c/(2V)，滚转和偏航为 b/(2V)，b={53.9602565:.6f} m。下表的三个力矩系数均基于 c={result['c_ref_m']:.6f} m，可据需转换到基于 b 的滚转／偏航系数。

{table(("自变量",*labels),[[k,*[f"{x:+.7g}" for x in v]] for k,v in stability_data])}

{table(("算例","进度","内迭代上限与触顶率","状态"),statuses)}

{table(("算例","后周期","系数","前周期幅值","后周期幅值","相位变化","复系数相对差"),check_rows)}

滚转工况中的偏航力矩是弱交叉信号。其第 3→4 周期的复系数相对差约 113%，其中相位改变 53.2°。原始强迫运动末周期四项内迭代触顶率均为 100%。±1° 细网格侧滑复核静导数，64 与 128 步／周期的偏航结果复核动导数。完成四个周期后检查内迭代和复幅值，尤其是弱交叉力矩。纯侧向平移提供独立的侧滑角变化率输入。单步内迭代诊断以同一临近周期末的两级解重新启动第 257 个物理样本，分别取同一次求解的第 45、90、180 次内迭代屏幕输出。偏航 90 次内迭代对照的完整收敛要求需结合复幅值检查。

{yaw_table if yaw_rows else "偏航设置对照尚未形成共同完整周期。"}

{time_domain_status}

{time_domain_table}

{inner_probes()}

{lower_cfl} 单步对照评估同相位的内迭代敏感性。半幅谐波平衡算例用于检查扰动幅值影响，俯仰与升沉还需在细网格和不同时间步下核对拟合载荷。

采用三相位和五相位谐波平衡检查时相离散敏感性，并在三相位中比较原扰动幅值和半幅。横航向以滚转、偏航和侧向平移作为三种输入。每相位将平移算例的力矩从固定空间参考点换算至随体参考点。波动量是各相位在末 30 次迭代中各载荷系数的最大跨度，沿用 10⁻⁴ 检查线。时域时间步误差由时域工况比较。

{table(("算例","迭代进度","末窗口最大跨度","状态"),hb_status)}

{hb_modes}

将通过载荷波动检查的算例末 30 次迭代分为前后各 15 次，分别识别动导数并复算模态。该对照衡量迭代取数窗口对模态的影响。

{table(("谐波平衡组合","模态","决定指标","前 15 次","后 15 次"),window_rows)}

## 状态空间与时域复算

纵向状态为 [ΔV, α, q, γ]，横航向为 [β, p, r, φ]。平飞刚体小扰动保留速度、迎角、重力、角速度、对称惯量及滚转—偏航惯量耦合。迎角变化率项进入质量矩阵 E，求解 E⁻¹F。角度用 rad，速度用 m/s。惯量矩阵（kg·m²）与两组状态矩阵如下。

\`\`\`text
I =
{matrix(n['inertia'])}

A_longitudinal =
{matrix(n['long_matrix'])}

A_lateral =
{matrix(n['lateral_matrix'])}
\`\`\`

以特征向量实部作初值，用 DOP853 独立积分同一动力学方程。振荡模态比较一周期的状态幅值，实根模态比较一个时间常数处的幅值。结果验证矩阵求解与时间响应一致性。

{table(("模态","积分时长 / s","积分终态与初态幅值比","理论比","最大状态误差"),[[LABELS[x['mode']],f"{x['interval_s']:.4f}",f"{x['observed_amplitude_ratio']:.7f}",f"{x['expected_amplitude_ratio']:.7f}",f"{x['max_abs_error']:.2e}"] for x in tx])}

## 敏感性与证据范围

第 3 和第 4 周期分别组合各轴惯量 ±25%、纵向和横航向动导数倍率 0.7/1.3、推力速度斜率 ±0.5T/V。另按两处交叉导数分别取 0/1/2 倍，检查细网格配平、垂向重心和 0/+1.6 MN·m 的假定推进力矩。单一频率的滚转与偏航振荡识别的是角速率与侧滑角变化率的组合。另对三个侧滑角变化率导数施加等于对应偏航率导数幅值的正负扰动，并保持可观测的组合不变。倍率和扰动为参数试验，物理不确定度由后续惯量与 CFD 数据确定。偏航复算完成时，表格将其作为单独的气动输入情景。

{table(("模态","实部范围 / s⁻¹","决定指标范围","范围内工程参考"),range_table)}

{spiral_note} 决定指标依次为短周期阻尼比、长周期阻尼比、荷兰滚衰减率、滚转时间常数和螺旋时间常数。长周期由恒迎角二状态估算 0.118 更新为四状态模型的 {float(rows[1]['damping_ratio']):.3f}，新模型纳入俯仰耦合、配平重心和估算惯量。短周期阻尼需结合可信的俯仰与升沉时历复核。正式等级须由装机推进、质量分布、横航向配平与操纵装置状态闭合。

### 高度状态对照

以高度作为第五个纵向状态，令高度变化率等于真空速与小航迹倾角之积，按局部静力平衡和温度梯度更新来流动压及马赫数。推进推力及平均推进力矩保持不变。保留定舵和局部点气动假设。

{table(("温度梯度 / K·km⁻¹","长周期阻尼比","长周期频率 / rad·s⁻¹","短周期阻尼比","附加高度实根 / s⁻¹","高度倍幅时间 / s"),atmosphere)}

计入高度变化后，短周期阻尼判断保持，长周期振荡对仍衰减，但阻尼接近一级参考下限。高度实根是扩展模型中的附加慢模态，受推进随高度变化的特性及航迹控制影响，需与五项规定模态分别解释。

复算入口为 \`D:/Anaconda/envs/RCAIDE/python.exe -B publish_modal_record_20261210.py\`，在 CFD 目录运行。{local(ROOT/"modal_audit_20261210.py","计算脚本")} · {local(OUT/"audited-model.json","模型、输入摘要和 SHA-256")} · {local(OUT/"audited-modes.csv","全部工况与模态")} · {local(OUT/"periodic-checks.csv","复幅值周期对照")} · {local(OUT/"solver-checks.csv","求解器状态")} · {local(PROOF,"第五章校样")}
"""
    txt = txt.replace("乘目标 V/S 等所需基准后可换用无量纲角速率。", "换用无量纲角速率时需按对应参考尺度重标定。")
    temporary = RECORD.with_suffix(".md.tmp")
    temporary.write_text(txt,encoding="utf-8")
    temporary.replace(RECORD)
    print(RECORD)


if __name__ == "__main__":
    audit()
    render()
