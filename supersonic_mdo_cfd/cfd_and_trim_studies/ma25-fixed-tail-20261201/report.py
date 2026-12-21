"""Generate the Chinese engineering handoff from the numerical results."""
from pathlib import Path
import screen as s
from screen import MAC
here=Path(__file__).resolve().parent
r=s.load(here/'results.json')
p,alt,g,cfd=r['candidate'],r['alternative'],r['ground'],r['cfd']
design=s.load(here/'screen.json')['candidate']
labels={'rotation':'抬轮（含外侧单发失效）','takeoff_oei':'离地后单发失效',
        'M085':'亚声速加速','M120':'跨声速','M250':'超声速加速','cruise':'巡航',
        'approach':'侧风进近','flare':'拉平姿态','go_around':'单发复飞'}
pick={'approach','flare','go_around'}
sel={k:next(row for row in p['stages'] if row['stage']==k and row['cg_case']==('min' if k in pick else 'max')) for k in labels}
c=sel['cruise']
alt_c=next(row for row in alt['stages'] if row['stage']=='cruise' and row['cg_case']=='max')
cg=p['fuel']['cruise']
high=cg['design'][1]
xhi=high['cg']
naked=cfd['naked_metrics']
installed=cfd['tail_metrics']
gap=naked['x_neutral']-.05*MAC-cg['physical'][1]['cg']
assert gap>0
out=f"""# Ma25 固定腹鳍与 V 尾联合设计

2026 年 12 月 1 日

完成了 **3,456 组概念方案筛选**和入选几何的装机检查。固定腹鳍满足所设抬轮、拉平和侧风接地的腹鳍净空，但侧风组合下主翼下折翼尖先触地。巡航方面，现有油箱的重心后界与 3–5% MAC 所需重心区间没有重叠。以下几何用作下一轮计算候选，概念筛选未通过联合验收。

## 几何和重心

计算基准采用主翼安装角 +3°、展向扭转 0° 和乘波前体安装角 −0.5°，并使用当前货舱与六台短舱的站位。

| 项目 | 双 V 尾 | 双固定腹鳍 |
|---|---:|---:|
| 单侧根部前缘 (x, y, z)，m | (73.00, ±2.60, 1.35) | (75.00, ±1.10, −0.85) |
| 单侧名义根弦／尖弦，m | 15.50／4.34 | 10.00／6.00 |
| 单侧名义展长，m | 14.50 | 2.65 |
| 安装角与外倾 | −16°，面与水平面夹角 35° | 垂直向下，0°安装角 |
| 翼型 | 4% 厚反弯双楔，厚度峰值在 42% 弦长 | 5% 厚对称双楔，厚度峰值在 42% 弦长 |
| 舵面 | 70% 弦处铰线，半展 17–94% 范围，端部渐变 | 固定 |
| 装机等效航向面积，m² | {r['geometric_fins']['vertical_tail']['side_area_m2']:.2f} | {r['geometric_fins']['ventral_fin']['side_area_m2']:.2f} |

装机等效面积按外露网格法向投影计算。V 尾纵向等效面积 {r['geometric_fins']['vertical_tail']['lift_area_m2']:.2f} m²。按筛选的面积与气动力臂，纵向尾容量 {p['volumes']['horizontal']:.3f}，V 尾与腹鳍的航向容量分别为 {p['volumes']['vertical_v']:.3f}、{p['volumes']['vertical_fin']:.3f}。V 尾的较大负安装角来自选定范围的边界，低速反向舵量已体现到工况表。反弯与对称翼型的概念比较中，后界巡航所需对称尾舵分别为 {c['tail_sym']:.1f}°、{alt_c['tail_sym']:.1f}°，线化压力阻力分别为 {c['drag_pressure_kn']:.1f}、{alt_c['drag_pressure_kn']:.1f} kN。差值低于当前粗网格与模型误差可支持的选型分辨率。对称翼型保留为可替换方案。

重心按 \\(x_G=(M_{{ZF}}+\\sum m_i x_i)/(m_{{ZF}}+\\sum m_i)\\) 计算。原巡航质量 351.241 t，原台账重心 53.993 m。四箱站位为 [28, 45, 52.5, 63.5] m，容量为 [110, 60, 25, 60] t。原尾翼等组合质量不能整项替换，中心估计从站位 64.8 m 移除其中 4.0 t，再加装约 {p['tail_mass_t']:.2f} t 的 V 尾与腹鳍。新尾部质量采用含附件的面密度估算，V 尾 39 kg/m²，腹鳍 45 kg/m²。新巡航质量 {cg['mass_t']:.3f} t，目标升力系数 {cfd['target_cl']:.5f}。用入选几何和原泵油结束分配，重心为 {p['cruise_nominal_fuel']['cg']:.3f} m。保留前箱 3 t 时，后界分配为 [{', '.join(f'{f:g}' for f in high['fuel'])}] t，得到 **{xhi:.3f} m**。允许前箱排空的数学后界是 **{cg['physical'][1]['cg']:.3f} m**。前界 {cg['physical'][0]['cg']:.3f} m 来自容量约束。输油连接、泵速和集油槽最小油量待核实。

| 阶段 | 机重 t | 燃油 t | 容量下重心范围 m |
|---|---:|---:|---:|
"""
for k in ('rotation','M085','M120','M250','cruise','approach'):
    f=p['fuel'][k]
    le,ri=(row['cg'] for row in f['design'])
    out+=f"| {labels[k]} | {f['mass_t']:.2f} | {f['fuel_t']:.2f} | {le:.2f}–{ri:.2f} |\n"
out+=f"""
## 巡航 3–5% MAC 与配平

采用 \\(S=1200\\) m²、MAC = {MAC:.4f} m、Ma 3.5、26 km、\\(q=18.463\\) kPa。 \\(x_N=x_r-c_r C_{{m_\\alpha}}/C_{{F_z\\alpha}}\\)，力矩参考点为机鼻后 44.816 m，系数力矩参考弦 34.8472 m。以 \\((x_N-x_G)/\\mathrm{{MAC}}\\) 表示静稳定裕度。无尾同一网格流程的压力解得到中立点 **{naked['x_neutral']:.3f} m**。即便不给尾翼正的迎角升力斜率，5% MAC 要求重心至少到 **{naked['x_neutral']-.05*MAC:.3f} m**，高于数学后界 **{gap:.3f} m**。旧装机加密压力去除旧尾载荷的估算，中立点为 {p['no_tail_focus_high']:.3f} m。俯仰稳定尾面增加正升力斜率，后置力臂使中立点继续向后。概念模型对旧尾质量替换量、前箱保留油量、尾部气动效率与压力斜率作组合敏感性计算，候选在重心后界的静裕度范围为 {min(v['sm'] for v in p['sensitivity']):.1f}–{max(v['sm'] for v in p['sensitivity']):.1f}% MAC。

"""
if installed:
    out+=f"""装机零舵压力解得到中立点 **{installed['x_neutral']:.3f} m**，以 {xhi:.3f} m 重心计为 **{installed['sm_pct']:.2f}% MAC**。进入 5% MAC 以内需要重心达到 {installed['cg_required_5']:.3f} m，超出有保留油量的后界 {installed['cg_required_5']-xhi:.3f} m。装机零舵等升力迎角 {installed['alpha']:.2f}°，压力俯仰力矩 {installed['moment_mnm']:+.2f} MN·m，压力阻力 {installed['pressure_kn']:.1f} kN。无尾等升力迎角 {naked['alpha']:.2f}°，压力俯仰力矩 {naked['moment_mnm']:+.2f} MN·m，压力阻力 {naked['pressure_kn']:.1f} kN。结果来自同一网格流程的一阶 Euler 压力，不含摩擦、实际短舱和喷流。等升力值采用局部直线{'插值' if installed['zero_point_inside_range'] else '外推'}。

"""
if 'control' in cfd:
    a=cfd['control']
    req=(f"{a['required_tail_up_deg']:+.1f}°" if a['required_tail_up_deg'] is not None
         and abs(a['required_tail_up_deg'])<50 else '超过可用行程')
    out+=f"""显式尾舵两侧上偏 8° 后，以等升力斜率修正迎角。V 尾舵等升力增矩 **{a['equal_lift_pitch_mnm_per_deg']:+.3f} MN·m/°**，8° 对应等升力压力阻力增量 **{a['pressure_delta_kN_equal_lift']:+.1f} kN**。计入 +0.8 MN·m 推进估计和主翼上偏 3°，线性外推的尾舵需求为 **{req}**，正值为上偏，负值为下偏。按两片尾舵各 25° 的可用行程外推，剩余力矩需求为 **{a['residual_at_25_mnm']:+.2f} MN·m**。这是用单次上偏割线的线性量级估计。

"""
ad=cfd['adjusted_metrics']
if ad:
    out+=f'''保留相同平面形和翼型，把 V 尾安装角从 −16° 调到 −12.5°。在同一重心、升力下，零舵压力力矩变为 **{ad['moment_mnm']:+.2f} MN·m**，压力阻力变为 **{ad['pressure_kn']:.1f} kN**，迎角 **{ad['alpha']:.2f}°**，静稳定裕度 **{ad['sm_pct']:.2f}% MAC**。该对照用于选定安装角方向。调整安装角后仍须验证舵偏下的纵向和航向导数。

'''
i=cfd.get('incidence_trim')
if i and 0<=i['fraction']<=1:
    sm=100*(i['x_neutral']-xhi)/MAC
    out+=f'''以 +0.8 MN·m 的推进力矩为中心值，两算例的等升力力矩插值得零舵巡航安装角 **{i['incidence_deg']:.2f}°**，迎角 **{i['alpha']:.2f}°**，压力阻力约 **{i['pressure_kn']:.1f} kN**，静裕度约 **{sm:.1f}% MAC**。因此可先用这个安装角作为下一轮配平起点。该安装角由两组算例插值获得。

'''
if (here/'pressure-components.csv').is_file():
    comp=[v for v in s.rows(here/'pressure-components.csv') if v['variant']=='candidate'
          and float(v['alpha'])==5.5 and float(v['beta'])==0.]
    if comp:
        out+='''装机迎角 5.5°、零舵压力分项如下。力矩取本次重心，抬头为正。

| 部件 | 升力 kN | 俯仰力矩 MN·m |
|---|---:|---:|
'''
        for v in comp:
            name={'front':'乘波前体','wing':'主翼和翼身融合段','body':'后续机身','vtail':'V 尾','fins':'固定双腹鳍','total':'合计'}[v['component']]
            out+=f"| {name} | {float(v['lift_kn']):+.1f} | {float(v['moment_mnm']):+.2f} |\n"
        out+='\n'
if 'yaw' in cfd:
    y=cfd['yaw']
    out+=f"""−16° 候选零舵在迎角 5.5°、侧滑 ±2° 得到 \\(C_{{n\\beta}}={y['cn_beta']:+.4f}\\)、\\(C_{{Y\\beta}}={y['cy_beta']:+.4f}\\)、\\(C_{{l\\beta}}={y['cl_beta']:+.4f}\\)，单位 rad⁻¹。该组导数对应零舵，适用于候选的偏航恢复趋势检查。采用实际巡航舵角的导数、偏航阻尼、短周期和荷兰滚仍需计算。

"""
out+=r"""按抬头力矩为正，尾翼的主贡献为 \(M_V=-(x_V-x_G)L_V+M_{V,0}\)。巡航配平求解同时满足
\[
C_L=C_{L,\mathrm{req}},\qquad
M_B+M_V+M_F+M_E+M_T=0 .
\]
其中 B 含主翼、前体及机身，F 为固定腹鳍，E 为升降副翼，T 为推进。尾舵左右通过 \(\delta_L=\delta_s+\delta_d,\delta_R=\delta_s-\delta_d\) 混控。等升力比较中，尾舵或升降副翼改变升力，因而必须同时调整迎角。小扰动斜率 \((\partial M/\partial\delta)_{L}=M_\delta-M_\alpha C_{L\delta}/C_{L\alpha}\)。压力配平阻力以同一构型和升力的压力阻力差定义，\(\Delta D_p=qS(C_{D,p,\mathrm{trim}}-C_{D,p,0})\)。因此只在同迎角比较舵偏前后压力，无法给出配平阻力。旧主翼舵在 0→12.5° 区间的等升力压力差和增矩分别约 +9.09 kN、+1.11 MN·m，本轮把这个割线外推到 3°。翼型线化模型按厚度、中弧线斜率和局部有效迎角积分，真实尾流干扰由装机压力算例核对。
"""
out+="""
## 起降净空

把当前主轮小车中心 57.0 m 与后轴 58.8 m 都作为俯仰转轴检查。静态地面 z = −7.0 m，侧风组合绕低侧主轮接地点 y = 7.0 m。相对轮轴的机身点坐标 xp、相对地面的高度 zp，绕俯仰角 θ 和滚转角 φ 变换后，净空为 \\((-x_p\\sin\\theta+z_p\\cos\\theta)\\cos\\phi-(y-y_\\mathrm{wheel})\\sin\\phi-\\Delta h\\)。压缩取总位移输入，其中抬轮 0.35 m 支柱＋0.10 m 轮胎，拉平和侧风 0.45＋0.15 m，敏感工况 0.65＋0.20 m。站位取当前几何，压缩与姿态为概念输入。

| 场景 | 俯仰／滚转 ° | V 尾 m | 腹鳍 m | 翼尖 m | 短舱 m | 后机身 m | 最先触地 |
|---|---:|---:|---:|---:|---:|---:|---|
"""
names={'wing':'下折翼尖','body':'机身','nacelles':'短舱','fin':'腹鳍','v_tail':'V 尾'}
for k,label in [('rotate','抬轮'),('flare','拉平'),('crosswind','侧风接地'),('stress','组合敏感点')]:
    row=g[k]
    th,ph,*_=s.SCENARIOS[k]
    clearance=' | '.join(f'{row["clearance"][v]:+.2f}' for v in ('v_tail','fin','wing','nacelles','body'))
    out+=f'| {label} | {th:g}／{ph:g} | {clearance} | {names[row["limiting"]]} |\n'
out+=f"""
刚性零滚转下，控制部件为腹鳍。小车中心轴的擦地角为 {g['rigid_center']['angles']['fin']:.2f}°，后轴为 {g['rigid_rear']['angles']['fin']:.2f}°。压缩 0.60 m、俯仰 5.5° 时，接地滚转几何上限为 **{g['crosswind']['roll_limit_deg']:.2f}°**。若要求 0.20 m 净空，3° 滚转工况还差 **{g['crosswind']['required_lift_for_0p2m']:.2f} m**。这一缺口由下折翼尖控制，单独改腹鳍无法消除。

## 各工况配平与操纵余量

表中的舵偏正值为上偏，采用每片尾舵 ±25° 和主翼升降副翼 ±25° 的初算行程。主翼巡航配平行程按用户目标限为 ±3°。侧风采用 6° 侧滑，最外侧单发额定静推力 287.4 kN、横向力臂 8.55 m，偏航力矩约 2.46 MN·m。单发初算由 V 尾差动抵消偏航，固定腹鳍只计入恢复导数，起飞时地面轮载承担余下侧向约束。着陆接地净空另按给定地面滚转角计算。跨声速初算沿用既有压力斜率，Ma 0.85 和 1.20 两段未过迭代标识。

| 工况 | Ma | 重心 m | 迎角 ° | 主翼对称 ° | 左尾舵 ° | 右尾舵 ° | 尾舵余量 ° | SM %MAC | Cnβ /rad |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
"""
for k,v in sel.items():
    out+=f"| {labels[k]} | {v['mach']:.3f} | {v['cg']:.2f} | {v['alpha']:.2f} | {v['elevon_up']:+.2f} | {v['tail_left']:+.2f} | {v['tail_right']:+.2f} | {v['tail_reserve']:+.2f} | {v['sm']:+.2f} | {v['cnb']:+.4f} |\n"
rot=sel['rotation']; oei=sel['takeoff_oei']
out+=f"""
抬轮按 2°/s² 俯仰角加速度与 1.42×10⁸ kg·m² 惯量，计算轮轴力矩和瞬时垂向支承。5° 姿态时，气动加推力竖向分量约为重力的 **{rot['lift_ratio']:.1%}**。固定舵偏点的垂向缺口约 **{(1-rot['lift_ratio'])*p['fuel']['rotation']['mass_t']*s.G:.0f} kN**。离地后的单发等升力姿态约 {oei['alpha']:.2f}°，当前目的是判定静力和几何余量，动态抬轮和失速裕度需补充。拉平行按 5.5° 姿态和 108.6 m/s 估算舵量，计算垂向支承比 {sel['flare']['lift_ratio']:.2f}，需接地速度和下滑轨迹才能闭合着陆动力学。进近和复飞例用着陆容量前界，各阶段重心端点的结果见附表。低速采用光洁构型压力，地面效应、轮舱、下洗和高迎角尾流未实算。另以翼身升力 ±10% 和零升压力力矩系数 ±0.02 计算敏感性。取飞机实际接地状态前，需要起落架压缩曲线、小车运动、轮胎挠度、机翼弹性、安装舵效和发动机推力随速度的资料。

图和原始数据随报告交付。附表提供各阶段容量端点、低速及巡航敏感性、气动压力分项、反弯翼型与对称翼型的坐标。当前证据支持保留固定腹鳍作为候选。现有油箱与巡航静裕度、下折翼尖与侧风净空这两项缺口仍须解决，随后才能复核控制余量和动态操稳。
"""
recommended=here/'recommended'/'preliminary-cases.csv'
if recommended.is_file():
    out+='\n## 调整安装角后的工况复算\n\n'
    out+='下表使用 −13.33° 的推荐外形，沿用上表的燃油端点和简化模型。\n\n'
    out+='| 工况 | 迎角 ° | 主翼对称 ° | 左尾舵 ° | 右尾舵 ° | 尾舵余量 ° | 垂向支承比 |\n|---|---:|---:|---:|---:|---:|---:|\n'
    for v in s.rows(recommended):
        k=v['stage']
        if v['cg_case']!=('min' if k in pick else 'max'):
            continue
        a,e,l,rr,margin,nz=(float(v[key]) for key in
            ('alpha','elevon_up','tail_left','tail_right','tail_reserve','lift_ratio'))
        out+=f"| {labels[k]} | {a:.2f} | {e:+.2f} | {l:+.2f} | {rr:+.2f} | {margin:+.2f} | {nz:.3f} |\n"
    out+='\n抬轮尾舵达到试算行程，5° 时垂向支承约为重力的 85%。推荐外形可用于后续净空和气动计算，需在实际舵偏、不同速度和推力下复核。\n'
(here/'联合设计报告.md').write_text(out,encoding='utf-8')


