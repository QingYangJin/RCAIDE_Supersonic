"""Generate the fixed-altitude wing-angle screening note."""
import csv
from reduce_wing import HERE,H,Q,TARGET,XC,CG0,W,labels,reduce
header = """# Ma25｜24.30 km 巡航安装角与扭转筛选

Mach 3.5，354.142 t，机身迎角目标 4–5°，目标附近 4.5°。参考面积 1200 m²，q = {q:.4f} kPa，需要的升力 3472.95 kN，要求 CL = {cl:.6f}。比较高度固定为 24.30 km（位势高度）。上一轮 26 km 在同一重量下要求 CL = 0.15676。主翼及尾舵均设零偏；沿用 165 m² V 尾及 −17.332° 固定安装角、前体和固定双腹鳍。使用相同机翼平面形、翼型与扭转转轴，重新生成翼身交界整流。机翼每段的绝对安装角均不超过 3°；下表外翼站位为半展向 24.980 m，从该站延续到端部。翼根与折点展向站位为 4.650 和 10.500 m。

新算例采用 Mach 3.5、一阶 SU2 Euler，以相邻机身迎角的直接算例夹住目标 CL。只对夹住的点插值；定舵中立点以同一几何、同一网格的 CMy 和 CFz 之差求得。残差下降至少两个数量级且末 30 步气动力与俯仰力矩系数最大跨度均不超过 0.0003 的算点进入处理。采用 C_L = W/(qS) 求等升力点，各方案换算到同一个动压，表中升力均为 3472.95 kN。55.20 m 是试算重心，力矩另计 +0.8 MN·m 的假定推进抬头贡献。用现有巡航载荷和油箱容量给出的重心区间检查零舵配平解，油箱几何后限 {cg:.3f} m。阻力为 Euler 压力阻力 + Cf=0.00115 估计摩擦，本轮按各方案湿面积计算；不含装机短舱、进排气和喷流，未做起降性能验收。

### 等升力比较

| 方案 | 根 / 折点 / 外翼 ° | 配平前等升力机身迎角 ° | 压力＋摩擦 kN | 55.20 m 力矩 MN·m | 零舵配平 CG m | 油箱内可达 | 中立点 m | 55.20 m 静裕度 |
|---|---|---:|---:|---:|---:|---|---:|---:|
"""

def main():
    ss, at45, raw=reduce()
    md=header.format(q=Q,cl=TARGET,cg=CG0)
    for r in ss:
        angles='/'.join(f"{r[k]:.2f}" for k in ('root_deg','kink_deg','tip_deg'))
        yes='是' if r['trim_cg_in_fuel_envelope'] else '否'
        md+=f"| {labels[r['tag']]} | {angles} | {r['operating_alpha_deg']:.3f} | {r['total_drag_kN']:.1f} | {r['pitch_at_55p20_MNm']:+.3f} | {r['trim_cg_m']:.3f} | {yes} | {r['neutral_m']:.3f} | {r['static_margin_at_55p20_pct']:.2f}% |\n"
    md+='\n### 固定机身迎角 4.50° 的升力余量\n\n'
    md+='| 方案 | CL | 升力余量 kN |\n|---|---:|---:|\n'
    for r in at45:
        md+=f"| {labels[r['tag']]} | {r['cl']:.5f} | {r['lift_residual_kN']:+.1f} |\n"
    md+='\n固定迎角表只用于检查升力余量。若升力缺口不为零，该行阻力不用于推荐。\n'
    md+='\n历史高 CL 筛选按自己的基准极线重新做了等升力比较，见 historical-matched-lift.csv。它采用旧尾翼和更高 CL，仅用于选择试验方向。本轮表面气动积分见 component-equal-lift.csv。力矩为机身坐标抬头正，压力积分里不含推进。各部件法向力和力矩随迎角的一阶斜率见 component-alpha-slopes.csv。\n'
    md+= """
随迎角变化见 [升力、阻力和俯仰力矩极线](wing-angle-polars.pdf)；翼角分布、等升力阻力差和静稳定裕度见 [方案对比图](wing-angle-cruise.pdf)。
"""
    section=HERE/'结论片段.md'
    if section.exists():
        md+='\n'+section.read_text(encoding='utf-8-sig')
    (HERE/'24.3km巡航翼角筛选.md').write_text(md,encoding='utf-8')
if __name__=='__main__':
    main()
