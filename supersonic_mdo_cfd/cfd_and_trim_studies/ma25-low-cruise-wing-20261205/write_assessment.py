"""Assemble the assessment only when the complete screening matrix is available."""
import csv
from pathlib import Path
from statistics import median
from reduce_wing import HERE,S,W,Q,QREF,CG0,MAC,XC,TARGET,PROP,reduce

def assess():
    rows, at45, raw=reduce()
    items={r['tag']:r for r in rows}
    wanted=set(('base-main','base-check','outboard','graded','uniform275','root275','check-root275'))
    if missing:=wanted-set(items):
        raise RuntimeError(f'Unfinished cases: {", ".join(sorted(missing))}')
    for r in rows:
        assert r['max_local_inc_deg']<=3
        assert abs(r['lift_kN']-W)<1e-6
        assert r['lo_alpha_deg']<=r['operating_alpha_deg']<=r['hi_alpha_deg']
    cs=HERE/'component-equal-lift.csv'
    with cs.open(encoding='utf-8-sig',newline='') as f:
        closure={r['tag']:r for r in csv.DictReader(f) if r['region']=='total'}
    assert set(closure)>=wanted
    closure_lim={k:max(abs(float(closure[tag][k])) for tag in wanted) for k in
                 ('lift_integration_error_kN','drag_integration_error_kN','moment_integration_error_MNm')}
    with (HERE/'component-alpha-slopes.csv').open(encoding='utf-8-sig',newline='') as f:
        slopes={(r['tag'],r['region']):r for r in csv.DictReader(f)}
    b0,b1,o,g,u,r0,r1=[items[tag] for tag in
                       ('base-main','base-check','outboard','graded','uniform275','root275','check-root275')]
    ml='pitch_slope_MNm_per_deg'
    ts=lambda p:sorted(float(slopes[tag,p][ml]) for tag in ('base-main','base-check'))
    fmt=lambda xs,n=2:f'{min(xs):.{n}f} 至 {max(xs):.{n}f}'
    alpha='operating_alpha_deg'
    sm='static_margin_at_55p20_pct'
    margin='minimum_static_margin_in_fuel_envelope_pct'
    npoint='neutral_m'
    p='pitch_at_55p20_MNm'
    cg='trim_cg_m'
    dd='paired_delta_drag'
    baseline=[b0,b1]
    nf=CG0+.05*MAC
    cfg_wing=[o,g,u,r0,r1]
    ao=min(cfg_wing,key=lambda z:abs(z[alpha]-4.5))
    if ao['tag']!='outboard':
        raise ValueError('Update assessment for closest candidate')
    lo=min(x[npoint] for x in rows)
    hi=max(x[npoint] for x in rows)
    def fmt_range(aa,key,n=2):return fmt([z[key] for z in aa],n)
    md=f"""### 判断与下一步

**24.30 km 的工作基准保留 +3° / +3° / +3°。** 降高度后，需求升力系数由 {W/(QREF*S):.5f} 降到 {TARGET:.5f}，减少 {100*(1-QREF/Q):.1f}%；基准已经以 {fmt_range(baseline,alpha,3)}° 满足平飞升力。翼角可用于改变机身迎角和载荷分配。本轮没有发现同时满足近 4.5°、油箱内零舵配平、3–5% MAC 定舵静裕度且可确认减阻的翼角组合。

- **接近 4.50° 的几何候选：** 保持翼根与折点 +3.00°，从折点往外减扭到 +2.30°。单套网格的等升力机身迎角为 {o[alpha]:.3f}°；压力加估算摩擦阻力相对同类网格基准是 {o[dd]:+.1f} kN，俯仰力矩变化 {o['paired_delta_moment']:+.2f} MN·m。现有重心后限 {CG0:.3f} m 对应俯仰残差 {o['pitch_at_cg_aft_limit_MNm']:+.2f} MN·m；在该重心保持零舵，所需推进抬头力矩 {o['prop_pitch_required_at_cg_aft_limit_MNm']:.2f} MN·m，对比假定 {PROP:.2f} MN·m。这个构型目前用于迎角对照。
- **翼根降到 +2.75° 的减阻未复现：** 带表面简化的网格相对本组基准变化 {r0[dd]:+.1f} kN，不简化重划结果相对本组基准变化 {r1[dd]:+.1f} kN。两组基准本身相差 {abs(b0['total_drag_kN']-b1['total_drag_kN']):.1f} kN。逐段小幅减角和全翼等量减角的差值分别为 {g[dd]:+.1f} kN、{u[dd]:+.1f} kN，均只作初筛。根部减角还改变了相邻翼身整流面；比较结果包含该影响。
- **静裕度约束仍主导选型：** 统计本轮结果，中立点为 {lo:.2f}–{hi:.2f} m，重心 55.20 m 时为 {fmt_range(rows,sm,1)}% MAC；即使把重心一直移至现有后限，静裕度最小仍为 {min(x[margin] for x in rows):.1f}% MAC。要达到 5% MAC，中立点须不晚于 {nf:.2f} m，本轮最靠前的中立点仍要前移 {lo-nf:.2f} m；重心若为 55.20 m，则中立点需位于 {XC+.03*MAC:.2f}–{XC+.05*MAC:.2f} m。零舵配平和 3–5% MAC 是独立要求，不能用一个代替另一个。

### 为什么少量改角调不出所需的静裕度

相对机身，局部机翼迎角随安装角和机身迎角一起改变。保持同一升力时，减小全翼安装角通常使机身迎角回升；只改外翼扭转则可以重分配沿展向的升力。这里外翼较后掠、气动载荷位置靠后，须同时看前体、外翼和 V 尾的压力变化。固定舵面的中立点由迎角变化所引起的力矩和法向力的斜率决定，单点抬头力矩改善不等于中立点前移。

基准两套压力网格分部件积分表明，机身迎角每增加 1°，绕 55.20 m 的外翼俯仰力矩变化 {fmt(ts('wing_outboard'))} MN·m，V 尾变化 {fmt(ts('vertical_tail'))} MN·m，乘波前体变化 +{fmt(ts('forebody'))} MN·m。全机法向力对迎角的斜率约 683–687 kN/°。按该斜率量级，要将中立点再前移 3 m，所需俯仰力矩斜率改变量约 +2.1 MN·m/°。下一批算例宜优先看各部件的载荷斜率，以及 V 尾面积或升力斜率对中立点的影响，并重新配平。

基准与候选全部比较的是同速度、同高度、同重量下的等升力零舵结果，升力平衡暂按气动升力等于重量，未加入推进法向力。表中的阻力只有当零舵力矩确实在可用重心处闭合时，才可用作该近似模型下的零舵配平阻力。表面压力独立积分与求解器结果的最大差为升力 {closure_lim['lift_integration_error_kN']:.2f} kN、压力阻力 {closure_lim['drag_integration_error_kN']:.2f} kN、俯仰力矩 {closure_lim['moment_integration_error_MNm']:.3f} MN·m；该核对检查积分和单位，不能消除网格差异。下一步建议以同拓扑变形网格复核几何增量，并用含装机短舱和实际推力线的模型重做等升力、等配平比较。
"""
    (HERE/'结论片段.md').write_text(md,encoding='utf-8')
    print('Assessment: all 7 rows present and equal-lift checks passed.')
    print(closure_lim)
if __name__=='__main__':
    assess()
