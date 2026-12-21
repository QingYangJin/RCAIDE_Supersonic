"""Write the engineering handoff from completed case receipts."""
import csv
import json
from reduce import HERE, XCG, S, W, BASE, MAC, THRUST_REF, q_at

def read(p):
    return json.loads(p.read_text())

def render():
    primary = read(HERE/'results.json')
    check = read(HERE/'verification-results.json')
    with (HERE/'altitude-trim.csv').open(encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    direct = primary.get('direct_five_deg_3p7_test')
    p = primary.get('five_deg_solution')
    v = check.get('five_deg_solution')
    lines = ['# Ma25：Mach 3.5 降高度巡航配平筛选', '',
             '计算重量 354.14 t，重心站位 55.414 m，主翼参考面积 1200 m²。沿用 76 m 站位、165 m² V 尾和固定双腹鳍，主翼升降副翼为零；固定 V 尾安装角 −17.332°，两侧尾舵后缘向上为正。压力算例不含实际短舱、进排气和喷流。', '',
             '在固定马赫数下，将 Euler 压力系数按该高度的动压恢复为载荷。求解 L=W 和 M_aero+0.8 MN·m=0；0.8 MN·m 是推进假定抬头力矩，主结果无推力升力分量。高度沿用原基准标准大气定义。静裕度由定舵压力法向力和俯仰力矩斜率求中立点，再除以 MAC。摩擦采用上一轮 Cf=0.00115 与相同湿面积。', '',
             '| 高度 km | q kPa | 等升力迎角 ° | 对称 V 尾舵角 ° | 总俯仰残差 MN·m | 定舵静裕度 % MAC | 压力＋摩擦 kN | 样本状态 |',
             '|---:|---:|---:|---:|---:|---:|---:|---|']
    for a in rows:
        state = '舵角、迎角均在样本内' if a['pitch_root_bracketed']=='True' and a['inside_angle_bracket']=='True' else '筛选边界'
        if a['pitch_root_bracketed']=='False':
            state = '采样内无力矩零点；舵角为残差最小的端点'
        if a['inside_angle_bracket']=='False':
            state += '；迎角外推'
        lines.append('| {:.1f} | {:.2f} | {:.2f} | {:+.2f} | {:+.2f} | {:.2f} | {:.0f} | {} |'.format(*(float(a[k]) for k in ('h_km','q_kpa','alpha_deg','tail_te_up_deg','pitch_residual_MNm','static_margin_percent','minimum_net_thrust_kN')),state))
    lines += ['', '## 5° 交叉核查', '',
              '三组网格采用相同外形生成与流动离散流程，但表面简化和体网格质量不同。第一组用 4.65°–5.60°，独立重划网格在 4.95°–5.25°；两组都覆盖 5°。差异用于识别敏感性，不能代替同拓扑或系统加密的收敛验证。']
    for label,b in [('主网格',p),('独立重划网格',v)]:
        if b is None:
            lines.append(f'- {label}：在已算舵量范围内无括住的 5° 配平根；见对应 results.json 的固定 5° 截面。')
        else:
            lines.append(f'- {label}：{b["h_km"]:.3f} km，V 尾后缘上偏 {b["tail_te_up_deg"]:.2f}°，所需净推力 {b["minimum_net_thrust_kN"]:.0f} kN，静裕度 {b["static_margin_percent"]:.2f}% MAC。')
    for label,b in [('主网格',primary),('独立重划网格',check)]:
        samples = b.get('fixed_5deg_by_deflection',[])
        if samples:
            lines.append('- '+label+'的固定 5° 力矩截面（各自按 L=W 定高度）：'+'；'.join(
                f'{r["tail_te_up_deg"]:+.0f}° 舵偏、{r["h_km"]:.2f} km、残余 {r["pitch_residual_MNm"]:+.2f} MN·m'
                for r in samples)+'。')
    if direct:
        lines.append(f'- 5°、上偏 3.70° 直接算例：等升力高度 {direct["h_km"]:.3f} km；俯仰残差 {direct["pitch_residual_MNm"]:+.2f} MN·m；压力＋摩擦 {direct["minimum_net_thrust_kN"]:.0f} kN。')
    if p and direct:
        direct_lift_at_25p4 = direct['cl']*q_at(25.4)*S
        lines.append(f'- 直接点如放回 25.4 km，固定 5° 和相同舵角，升力约 {direct_lift_at_25p4:.0f} kN，比所需 {W:.0f} kN 少 {W-direct_lift_at_25p4:.0f} kN。')
    if p and not v and direct:
        deltas = [x['minimum_net_thrust_kN'] for x in check['fixed_5deg_by_deflection']]
        lines += ['', f'结论：约 25 km 可把满足升力的迎角降至 5°；直接点的俯仰残差仍为 {direct["pitch_residual_MNm"]:+.2f} MN·m。主网格给出的舵角没有通过交叉核查。在 5° 附近，压力＋摩擦所需净推力约 {min([*deltas,p["minimum_net_thrust_kN"],direct["minimum_net_thrust_kN"]]):.0f}–{max([*deltas,p["minimum_net_thrust_kN"],direct["minimum_net_thrust_kN"]]):.0f} kN，属于筛选量级。']
    if p and direct:
        assumed = THRUST_REF*.45
        estimates = [p['minimum_net_thrust_kN'],direct['minimum_net_thrust_kN']] + [
                    a['minimum_net_thrust_kN'] for a in check['fixed_5deg_by_deflection']]
        min_d,max_d = min(estimates),max(estimates)
        lines += ['', f'上述候选点推力需求量级为 {min_d:.0f}–{max_d:.0f} kN（每台 {min_d/6:.1f}–{max_d/6:.1f} kN）；若仍沿用 45% 推力情景，缺口约 {min_d-assumed:.0f}–{max_d-assumed:.0f} kN。']
        neutral_lo,neutral_hi = XCG+.03*MAC,XCG+.05*MAC
        lines.append(f'保持该重心时，3%–5% MAC 所需中立点为 {neutral_lo:.2f}–{neutral_hi:.2f} m。主网格 5° 根的中立点为 {p["neutral_m"]:.2f} m；单调高度和舵角未把静裕度压至设计区间。')
    old = BASE['alpha_deg']
    a26 = rows[0]
    lines += ['', f'旧安装角插值为 {old:.2f}°；新网格在 26 km 的等升力外推迎角为 {float(a26["alpha_deg"]):.2f}°，此项须结合样本状态阅读。', '', '交叉核查未复现主网格的俯仰平衡，因此这些数据只限定下一轮的舵角和推力核算范围。原 26 km 结果为不同安装角的极线插值；重新生成固定安装角和舵面的算例只提供新的筛选证据。', '',
              '## 推进与验收', '',
              f'按现方案六台 TBCC，全机参考静推力 {THRUST_REF:.2f} kN。45% 只给出 {THRUST_REF*.45:.2f} kN 的对比情景。用各行压力阻力和估算摩擦之和作为无实际短舱和喷流的净推力需求估计；除以 6 得单台需求，除以参考静推力得需求比值。可用净推力、推进力矩与 TSFC 还需同一装机口径下的推进性能图。', '',
              '主翼升降副翼的已有等升力舵效仅作为另一个构型的量级对照：1.113 MN·m / 12.5°，按候选点动压修正为约 0.10 MN·m/°，上偏 3° 约补 0.30 MN·m。对照 3.70° V 尾直接点的低头残差，不足约 2.34 MN·m。对照独立零舵点仍不足约 0.44 MN·m。此项不是四个舵面共同偏转的 CFD，不能外推到大舵角。', '',
              '如需确定是否继续优化，先验证同一体网格拓扑上的带舵增量，或采用系统加密重复配平；再接入发动机装机净推力及 TSFC 随 Mach、高度和油门变化的性能表。若要继续满足 3%–5% MAC，另设中立点和重心约束。', '',
              '本轮未改变公开报告基准，也未用降低巡航高度替代静稳定目标或起降验收。']
    (HERE/'巡航高度与配平筛选.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')

if __name__ == '__main__':
    render()
