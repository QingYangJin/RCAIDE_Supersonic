"""Summarize the two mesh comparisons and generate a reviewable candidate record."""
import json
from reduce_screen import HERE, CG0, MAC, MASS, PROP, TANK_CRUISE, reduce

def main():
    rows, vals=reduce()
    keyed={(r['tag'],r['alpha_deg']):r for r in vals}
    pair=[keyed[(k,4.3)] for k in ('main-zero','check-zero')]
    f,g=(r['normal_force_kN'] for r in pair)
    a,b=(r['trim_cg_m'] for r in pair)
    cg=(f*a+g*b)/(f+g)
    err=f*(a-cg)/1000
    fuel=[r['aft_to_mid_transfer_t_for_trim'] for r in pair]
    gear=8.1004
    st=[r['margin_at_trim_pct'] for r in pair]
    foc=[r['neutral_m'] for r in pair]
    shift=[r['forward_focus_shift_for_5pct_m'] for r in pair]
    drag=[r['total_drag_kN'] for r in pair]
    hi=[r['equal_lift_height_km'] for r in pair]
    md=f"""### 推荐点：原尾翼、4.30°、零舵偏

推荐以 {min(hi):.2f}–{max(hi):.2f} km 的 4.30° 作为低迎角巡航候选。主翼和尾翼均零舵偏，仍用 −17.332° 固定 V 尾和原固定腹鳍。两套压力网格在 354.14 t、Mach 3.5、+0.8 MN·m 推进假定下，各自有油箱容量内的配平解。两套网格分别要求后箱向中箱转 {fuel[0]:.2f} t 与 {fuel[1]:.2f} t。若暂用共同重心 {cg:.3f} m 起算，对应转油 {(CG0-cg)*MASS/18.5:.2f} t；其两网格最坏俯仰残差仍为 {err:.3f} MN·m，须核实实际舵效或采用更可信的压力模型确定最终油量表。按主网格，若不改变几何和舵位，推进抬头力矩至少约 {PROP-pair[0]['pitch_residual_at_base_MNm']:.2f} MN·m，才有重心容量内的配平解。

用 4.30°–4.50° 的定舵斜率估计，双网格中立点 {min(foc):.2f}–{max(foc):.2f} m，分别配平时静裕度约 {sum(st)/len(st):.1f}% MAC。保持相应配平重心，若要把裕度降到 5%，中立点还需前移约 {min(shift):.2f}–{max(shift):.2f} m；硬将重心后移会超出该油箱布置的巡航后限。应优先评估翼身组合体升力增量沿轴向的位置，再复核配平。当前方案尚未满足 3%–5% MAC 目标。

六发合计估算净推力需求 {min(drag):.0f}–{max(drag):.0f} kN（平均每台 {min(drag)/6:.0f}–{max(drag)/6:.0f} kN）；相对 776 kN 假定情景仍差约 {min(drag)-776.016:.0f}–{max(drag)-776.016:.0f} kN。短舱与动力耦合未计入。起降使用独立重心调度；原货位方案前配油着陆方案中前轮载荷为 {gear:.2f}%，本轮没有复核起降净空和控制余量。

"""
    if ('check-inc18',4.5) in keyed:
        r,s=(keyed[(k,4.5)] for k in ('fixed-inc18','check-inc18'))
        d,e=(x['normal_force_kN'] for x in (r,s))
        xopt=(d*r['trim_cg_m']+e*s['trim_cg_m'])/(d+e)
        xo=min(xopt,CG0)
        dm=max(abs((xo-x['trim_cg_m'])*x['normal_force_kN']/1000) for x in (r,s))
        fit='各自可' if r['trim_cg_within_fuel_bounds'] and s['trim_cg_within_fuel_bounds'] else '并非均能'
        md+=f"""### 严格 4.50° 的尾翼微调对照

原安装角零舵在 4.50° 要求 55.581 m 与 55.202 m，主网格重心超过 55.414 m 后限。独立重划后，−17° 安装角的解也不支持相同的配平重心。

将安装角从 −17.332° 改为 −18°，在 {r['equal_lift_height_km']:.2f} / {s['equal_lift_height_km']:.2f} km 给出 4.50° 等升力点；两网格{fit}在油箱容量内配平，要求重心分别为 {r['trim_cg_m']:.3f} / {s['trim_cg_m']:.3f} m。共同重心下至少有 {dm:.2f} MN·m 的力矩不一致。压力与摩擦之和为 {r['total_drag_kN']:.0f} / {s['total_drag_kN']:.0f} kN。保留它作为必须达到 4.50° 时的验证方案。优先采用原尾翼的 4.30° 候选推进设计。
"""
        if 'margin_at_trim_pct' in r:
            md+=f"\n−18° 主网格以 4.30° 和 4.70° 估定舵静裕度为 {r['margin_at_trim_pct']:.2f}% MAC；独立网格在此尾翼安装角只直接复算 4.50°，没有对应斜率。\n"
    md+="\n复算入口见 direct.py、verify_tail.py 和 reduce_screen.py。求解日志及输入位于各算例目录，上一轮算例未覆盖。\n"
    result={'preferred_geometry':json.loads((HERE/'main-zero/design.json').read_text(encoding='utf-8-sig')),
            'body_alpha_deg':4.30,'mach':3.5,'mass_t':MASS,
            'prop_pitch_assumption_MNm':PROP,'mean_screening_cg_m':cg,
            'worst_moment_at_screening_cg_MNm':err,'retuned_per_grid':pair,
            'static_margin_target_pct':[3,5], 'static_margin_target_met':False,
            'installed_thrust_verified':False}
    (HERE/'preferred-cruise-case.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    (HERE/'结论片段.md').write_text(md,encoding='utf-8')

if __name__=='__main__':
    main()
