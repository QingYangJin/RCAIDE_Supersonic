"""Generate the 4.5-degree design review from settled case receipts."""
from reduce_screen import CG0, CG_LOW, HERE, LABELS, reduce

HEADER = """# Ma25｜Mach 3.5，机身迎角 4.5° 巡航筛选

计算重量 354.142 t（重力 3472.95 kN），参考面积 1200 m²，MAC 34.7995 m。主翼局部安装角统一 +3°、零扭转，乘波前体与固定双腹鳍沿用。腹鳍根部站位 75 m、展高 2.65 m、根弦 10 m。各 V 尾方案均为双侧名义面积合计 165 m²、根部前缘站位 76 m、外倾 44°、根弦 12.099 m、单侧沿翼面展长 11.319 m、相对厚度 4% 的原反弯翼型。主翼升降副翼均为 0°，固定安装角方案的 V 尾舵均为 0°。正舵偏指两侧后缘上偏。

沿用货位 64 m 的质量方案，短舱不平移；假定改变尾翼固定安装角不改变设计质量。质量表对应名义重心 55.4144 m。巡航总燃油 113.9 t；油箱站位 28、45、52.5、63.5 m，容量 110、60、25、60 t。名义分布 [3、25.9、25、60] t 已是保留前箱 3 t 的最大后重心分布。按容量约束，巡航几何重心范围 {lo:.3f}–{hi:.3f} m。配平重心需要前移时，优先由 63.5 m 油箱向 45 m 油箱转油；管路、转油速率和跨阶段油量调度待核。

### 计算口径

- 4.50° 是直接流场计算迎角。本轮采用一阶 SU2 Euler，固定 Mach 3.5。每点以末 30 步均值取系数，合格点要求密度残差降低至少两个数量级，且三个气动系数的末 30 步幅宽均不超过 0.0003。两组网格用于检查重划网格的影响。
- 以 qS CL = W 反算等升力动压。26 km 的动压锚点为 18.4627 kPa，以同一标准大气温度梯度反算高度。表内为位势高度；25 km 附近几何高度高约 0.10 km。
- 配平公式为 M = qS[c_ref Cm + (x_CG − x_ref) CFz] + M_T。参考点 x_ref = 44.816 m、力矩参考弦长 c_ref = 34.8472 m，抬头为正。主计算假定推进抬头力矩 +0.8 MN·m、推力垂直分量为 0。给定迎角与几何后，按该点法向力反算重心。
- 定舵中立点 x_N = x_ref − c_ref ΔCm/ΔCFz；静裕度为 (x_N − x_CG)/MAC。4.30° 和 4.70° 同网格的差分用于估计 4.5° 附近静裕度，未包含推进导数。
- 合计阻力为压力与估算摩擦之和；摩擦采用 Cf = 0.00115 与参考湿面积 4762.09 m²。实际短舱、进排气、喷流未建入压力网格。本机装机净推力和油耗图仍缺，776 kN 仅作原方案 45% 参考静推力情景。合计阻力不等于舵偏增加的配平阻力。

### 4.5° 直接结果

| 方案 | 等升力高度 km | 动压 kPa | CL | 55.414 m 时力矩 MN·m | 配平 CG m | 由后箱向中箱转油 t | 压力＋摩擦 kN |
|---|---:|---:|---:|---:|---:|---:|---:|
"""

def row(r):
    fuel=r['aft_to_mid_transfer_t_for_trim']
    return f"| {LABELS[r['tag']]} | {r['equal_lift_height_km']:.3f} | {r['q_kpa']:.3f} | {r['cl']:.5f} | {r['pitch_residual_at_base_MNm']:+.3f} | {r['trim_cg_m']:.3f} | {f'{fuel:.2f}' if fuel is not None else '不可达'} | {r['drag_pressure_kN']:.0f} + {r['drag_skin_kN']:.0f} = {r['total_drag_kN']:.0f} |"

def make():
    cases,polar=reduce()
    names=['main-zero','check-zero','check-up5','check-down5','fixed-inc17','check-inc17','fixed-inc18','check-inc18']
    vals={r['tag']:r for r in cases}
    txt=HEADER.format(lo=CG_LOW,hi=CG0)+'\n'.join(row(vals[k]) for k in names if k in vals)+'\n'
    txt+='\n### 相邻迎角和定舵斜率\n\n'
    txt+='| 方案 | 4.30° 等升力高度 km | 4.50° 等升力高度 km | 4.70° 等升力高度 km | 中立点 m | 55.414 m 时静裕度 | 该网格配平时静裕度 |\n|---|---:|---:|---:|---:|---:|---:|\n'
    for name in names:
        if name not in vals or 'neutral_m' not in vals[name]:
            continue
        r=vals[name]
        x={z['alpha_deg']:z for z in polar if z['tag']==name}
        txt+=f"| {LABELS[name]} | {x[4.3]['equal_lift_height_km']:.3f} | {x[4.5]['equal_lift_height_km']:.3f} | {x[4.7]['equal_lift_height_km']:.3f} | {r['neutral_m']:.3f} | {r['margin_at_base_pct']:.2f}% | {r['margin_at_trim_pct']:.2f}% |\n"
    txt+='\n其余迎角与系数见 direct-polar.csv；4p5-power-sensitivity.csv 提供推进力矩和推力方向敏感性；grid-comparison.csv 给出两网格共用重心时的最小最坏力矩残差。\n'
    note=HERE/'结论片段.md'
    if note.exists():
        txt+='\n'+note.read_text(encoding='utf-8-sig')
    (HERE/'4.5度巡航设计复算.md').write_text(txt,encoding='utf-8')
if __name__=='__main__':
    make()
