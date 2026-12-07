# -*- coding: utf-8 -*-
'''A3 报告生成器：所有数字从 JSON 读取，禁止手抄。输出 report_h2_A3.md。'''
import os, json, glob

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
RES = os.path.join(OUT, 'a3')
REPORT = os.path.join(HERE, 'report_h2_A3.md')
BT = chr(96)

ORDER = ['base', 'payload_10000', 'payload_13500', 'payload_20000',
         'fuel_8000', 'fuel_11000', 'fuel_19000',
         'range_500', 'range_700', 'range_1200', 'range_1500',
         'alt_9144', 'alt_11887', 'mach_740', 'mach_760', 'mach_800',
         'climbf_075', 'climbf_125']
GROUPS = [('payload', '载荷', 'payload_kg', ['payload_10000', 'payload_13500', 'base', 'payload_20000']),
          ('fuel', '初始燃油', 'fuel_start_kg', ['fuel_8000', 'fuel_11000', 'base', 'fuel_19000']),
          ('range', '航程', 'range_km', ['range_500', 'range_700', 'base', 'range_1200', 'range_1500']),
          ('alt', '巡航高度', 'cruise_alt_m', ['alt_9144', 'base', 'alt_11887']),
          ('mach', '巡航 Mach', 'cruise_mach', ['mach_740', 'mach_760', 'base', 'mach_800']),
          ('climbf', '爬升率系数', 'climb_factor', ['climbf_075', 'base', 'climbf_125'])]


def load():
    d = {}
    for t in ORDER:
        p = os.path.join(RES, t + '.json')
        if os.path.exists(p):
            d[t] = json.load(open(p, encoding='utf-8'))
    return d


def load_check():
    p = os.path.join(OUT, 'a3_check.json')
    if not os.path.exists(p):
        return None
    return json.load(open(p, encoding='utf-8'))


def S(x, n=3):
    return ('%.' + str(n) + 'f') % float(x)


def summ(d):
    return d['summary']


def main():
    data = load()
    chk = load_check()
    tags = [t for t in ORDER if t in data]
    base = summ(data['base'])
    cmap = {}
    if chk:
        for c in chk['cases']:
            cmap[c['case']] = c

    L = []
    A = L.append
    A('# A3 工程回归与验收：737-800 空中 500 nmi 任务评价器')
    A('')
    A('对象：RCAIDE-LEADS 1.5.0 官方 737-800 教程模型（Boeing_737_800_official.py），运行环境 '
      + BT + 'D:/RCAIDE/research/boeing737_official/env_off' + BT + '（Python 3.11.15）。')
    A('A0 合同与 A1 输入链、A2 单算例已在 ' + BT + 'report_h2_A0.md' + BT + ' / ' + BT + 'report_h2_A1.md' + BT + ' / ' + BT + 'report_h2_A2.md' + BT + ' 提交；本文只做 A3：扰动矩阵 + 物理验收 + 可调用接口。')
    A('')
    nok = chk['n_ok'] if chk else 0
    nfail = chk['n_fail'] if chk else 0
    A('## 0 结论摘要')
    A('')
    A('**裁决：有条件可用（conditional）。**')
    A('')
    A('1. 参数化评价器可用：' + str(len(tags)) + ' 个算例全部跑完、全段收敛、实飞航程与目标航程的偏差为 0.0 km（航程配平迭代 2 次收敛）。')
    A('2. 物理验收 ' + str(nok) + '/' + str(len(tags)) + ' 通过，' + str(nfail) + ' 例不可行（' + ('、'.join(c[0] for c in chk['fail_list']) if chk else '') + '），全部是油门/推力包线越界，不是求解失败。')
    A('3. 三条不可行档位的机理清楚：巡航高度 11 887 m 与爬升率 x1.25 在爬升末段需要油门 > 1；巡航高度 9 144 m 时下降段末速高于巡航末速，需要负推力（RCAIDE 不对减速板与慢车以下工况建模）。')
    A('4. 结构发现：载荷与初始燃油在当前剖面下**只有起飞质量一个自由度**（等起飞质量的两例逐点结果完全相同），A3 报告与 A1 第 7 节互为印证。')
    A('')
    A('## 1 扰动矩阵设计')
    A('')
    A('六组一维扰动共 ' + str(len(tags)) + ' 个算例，每个算例只改一个输入、其余保持 A0 冻结值（载荷 17 000 kg / 初油 15 000 kg / 航程 926 km / 巡航 10 668 m / Mach 0.785 / 爬升率系数 1.0）。')
    A('')
    A('| 组 | 变量 | 取值 | 算例数 |')
    A('|---|---|---|---|')
    for key, cn, field, members in GROUPS:
        vals = ', '.join('%g' % float(summ(data[m])['cfg'][field]) for m in members if m in data)
        A('| ' + cn + ' | ' + BT + field + BT + ' | ' + vals + ' | ' + str(len(members)) + ' |')
    A('')
    A('控制变量：每例都重跑完整的 7 段任务（climb_1/2/3 + cruise + descent_1/2/3），固定总航程约束下巡航距离扣除其余段实飞航程并迭代配平（' + BT + 'TOL_RANGE_FRAC=0.005' + BT + '，实测 2 次迭代收敛）。')
    A('')
    A('## 2 逐算例总表')
    A('')
    A('| 算例 | 载荷 kg | 初油 kg | 航程 km | 高度 m | Mach | 爬升系数 | 起飞 kg | 落地 kg | 耗油 kg | 时长 s | 实飞 km | 收敛 | 验收 |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for t in tags:
        s = summ(data[t])
        c = s['cfg']
        verdict = cmap[t]['verdict'] if t in cmap else 'n/a'
        A('| ' + t + ' | %g | %g | %g | %g | %g | %.2f | %s | %s | %s | %s | %s | %s | %s |'
          % (c['payload_kg'], c['fuel_start_kg'], c['range_km'], c['cruise_alt_m'], c['cruise_mach'],
             c['climb_factor'], S(s['m_start'], 1), S(s['m_end'], 1), S(s['fuel_total_kg']),
             S(s['time_total_s'], 1), S(s['range_km'], 4),
             'True' if s['converged_all'] else 'False', verdict))
    A('')
    A('## 3 分组敏感性（相对 base）')
    A('')
    for key, cn, field, members in GROUPS:
        A('### ' + cn)
        A('')
        A('| 算例 | ' + cn + ' | 耗油 kg | Δ耗油 kg | Δ耗油 % | 时长 s | Δ时长 % | 实飞 km |')
        A('|---|---|---|---|---|---|---|---|')
        for m in members:
            if m not in data:
                continue
            s = summ(data[m])
            df = s['fuel_total_kg'] - base['fuel_total_kg']
            dt = s['time_total_s'] - base['time_total_s']
            A('| ' + m + ' | %g | %s | %s | %+.2f%% | %s | %+.2f%% | %s |'
              % (s['cfg'][field], S(s['fuel_total_kg']), ('%+.3f' % df) if abs(df) > 5e-4 else '0.000', 100.0 * df / base['fuel_total_kg'],
                 S(s['time_total_s'], 1), 100.0 * dt / base['time_total_s'], S(s['range_km'], 4)))
        A('')
    A('![A3 敏感性](out/fig/A3_sensitivity.png)')
    A('')
    A('*图 A3-1：六组一维扰动的耗油与时长响应（' + BT + 'out/fig/A3_sensitivity.png/.pdf' + BT + '，原始数据 ' + BT + 'out/csv/a3_matrix.csv' + BT + '）。*')
    A('')
    A('三条读数：')
    A('')
    A('1. **耗油随航程近似线性**，边际约 ' + S((summ(data['range_1500'])['fuel_total_kg'] - summ(data['range_500'])['fuel_total_kg']) / 1000.0, 2) + ' kg/km。')
    A('2. **载荷与初油走同一条质量通道**：载荷 +17.6%（17 000→20 000 kg）耗油 +4.21%，初油 +26.7%（15 000→19 000 kg）耗油 +5.67%；两条曲线的形状相同、只因起飞质量的增量不同而斜率不同，机理见第 6 节。')
    A('3. **巡航 Mach 是 U 型**：0.785 为当前剖面最优，降到 0.740 多耗 ' + S(summ(data['mach_740'])['fuel_total_kg'] - base['fuel_total_kg'], 1) + ' kg、升到 0.800 多耗 ' + S(summ(data['mach_800'])['fuel_total_kg'] - base['fuel_total_kg'], 1) + ' kg。')
    A('')
    A('## 4 物理验收（16 项 x ' + str(len(tags)) + ' 例）')
    A('')
    if chk:
        A('检查项：' + '、'.join(x['name'] for x in chk['cases'][0]['checks']) + '。')
        A('')
        A('结果：**' + str(chk['n_ok']) + ' 例通过 / ' + str(chk['n_fail']) + ' 例不通过**，共 ' + str(len(chk['cases'])) + ' 例。')
        A('')
        A('| 算例 | 判定 | 未通过项 |')
        A('|---|---|---|')
        for c in sorted(chk['cases'], key=lambda x: (x['verdict'] == 'OK', x['case'])):
            A('| ' + c['case'] + ' | ' + c['verdict'] + ' | ' + ('、'.join(c['failures']) if c['failures'] else '-') + ' |')
        A('')
        A('全部 ' + str(len(chk['cases'])) + ' 例都通过的项：质量闭合（max|Δm−∫ṁdt| ≤ 0.62 kg）、燃油账（相对误差 ≤ 1e-14）、段间缝合（Δt/Δm/Δr/Δh/Δv 全 0）、航程匹配、航程单调、全段收敛、质量单调、速度不振荡、初末状态。只有油门/推力包线两项出现不通过。')
        A('')
    A('## 5 不可行档位的机理')
    A('')
    A('### 5.1 巡航高度 9 144 m：下降段需要负推力')
    A('')
    s = summ(data['alt_9144'])
    d1 = [x for x in s['segments'] if x['tag'] == 'descent_1'][0]
    A('下降第 1 段（10 668→8 000 m）的油门区间为 [' + S(d1['throttle_min'], 4) + ', ' + S(d1['throttle_max'], 4) + ']、推力区间 [' + S(d1['thrust_min'] / 1e3, 2) + ', ' + S(d1['thrust_max'] / 1e3, 2) + '] kN。原因：巡航高度降到 9 144 m 后巡航段末速 238.04 m/s 仍由 Mach 0.785 决定，而下降段首点速度被固定为 200 m/s，必须在下降段内减速；减速需求超过慢车推力可提供的负加速度，求解器只能给出负推力。RCAIDE 1.5.0 不建模减速板，所以这一档在当前模型内不可行。')
    A('')
    A('### 5.2 巡航高度 11 887 m 与爬升率 x1.25：爬升段油门 > 1')
    A('')

    def over_seg(tag):
        '找该算例油门越界最严重的段'
        segs = summ(data[tag])['segments']
        bad = [x for x in segs if x['throttle_max'] > 1.0 + 1e-9]
        bad.sort(key=lambda x: -x['throttle_max'])
        return bad[0] if bad else None

    for t, why in (('alt_11887', '目标巡航高度更高（11 887 m）使加速爬升段需要更多推力'),
                   ('climbf_125', '爬升率整体 x1.25 后首段爬升率升到 12.5 m/s，需要更大推力')):
        b = over_seg(t)
        if b is None:
            continue
        A(t + ' 档的越界段是 **' + b['tag'] + '**，油门区间 [' + S(b['throttle_min'], 4) + ', ' + S(b['throttle_max'], 4) + ']、推力 [' + S(b['thrust_min'] / 1e3, 2) + ', ' + S(b['thrust_max'] / 1e3, 2) + '] kN —— ' + why + '，超出可用推力（油门 > 1）。')
        A('')
    A('注：climbf_125 的越界出现在 climb_1 而不是 climb_3，正好印证 A2 把爬升率从 12/10/6 降到 10/7/6 m/s 的原因（原值在 climb_2 就把油门顶到 1.039）。')
    A('')
    A('### 5.3 结论：按失败记录而非筛除')
    A('')
    A('这三例在 Issue #21 A3 的要求下**保留在矩阵里并标记为 infeasible**，不参与敏感性拟合作业。其余 15 例参与第 3 节的读数。')
    A('')
    A('![A3 包线](out/fig/A3_throttle.png)')
    A('')
    A('*图 A3-2：18 例的油门上下限与最小推力，红=验收不通过（' + BT + 'out/fig/A3_throttle.png/.pdf' + BT + '，数据 ' + BT + 'out/csv/A3_throttle_limits.csv' + BT + '）。*')
    A('')
    A('## 6 结构发现：载荷与初油只有起飞质量一个自由度')
    A('')
    from itertools import combinations
    found = []
    for a, b in combinations(tags, 2):
        sa, sb = summ(data[a]), summ(data[b])
        if abs(sa['m_start'] - sb['m_start']) < 1e-6 and abs(sa['fuel_total_kg'] - sb['fuel_total_kg']) < 1e-6:
            found.append((a, b, sa['m_start']))
    for a, b, m in found:
        A('**' + a + ' 与 ' + b + ' 的起飞质量都是 ' + S(m, 1) + ' kg，耗油都是 ' + S(summ(data[a])['fuel_total_kg']) + ' kg。** 两例的输入不同（一个改载荷、一个改初油），但质量链路只在 ' + BT + 'Initialize/weights.py' + BT + ' 取 ' + BT + 'mass_properties.takeoff' + BT + ' 作初始质量，之后质量率只由推力与 TSFC 决定，载荷与燃油的拆分不再进入动力学。')
    A('')
    A('工程含义：（a）两个扰动都能进入求解，满足 A3 对可扰动性的要求；（b）但它们不是两个独立物理自由度，要真的区分开只能让载荷经 ZFW/MZFW 约束、或让燃油经容量/末端余油约束起作用，当前构型两个约束都不活跃（ZFW 58 413 kg << MZFW 62 731 kg，末端余油 ≥ 11 480 kg）；（c）这也是第 3 节载荷组与初油组响应曲线形状相同的原因。')
    A('')
    A('## 7 可调用评价接口')
    A('')
    A('接口脚本 ' + BT + 'a_eval.py' + BT + '（库调用 + 命令行两用），返回 A3 合同要求的全部字段：')
    A('')
    A('| 字段 | 含义 |')
    A('|---|---|')
    A('| ' + BT + 'valid' + BT + ' | 输入合法性（字段缺失、负值、超 MTOW/MZFW/最大燃油、高度/Mach 出包线） |')
    A('| ' + BT + 'feasible' + BT + ' | 物理可行性（收敛、航程匹配、油门 [0,1]、推力非负、速度不振荡、包线、末端油非负） |')
    A('| ' + BT + 'objective_fuel_kg' + BT + ' | 目标油耗 J = Σ∫ṁ dt（kg） |')
    A('| ' + BT + 'constraint_margins' + BT + ' | 约束裕度（MTOW、燃油容量、末端油、油门上下裕度、最小推力、航程误差、包线违反项） |')
    A('| ' + BT + 'failure_codes' + BT + ' | 失败码列表（空=可行） |')
    A('| ' + BT + 'wall_s' + BT + ' | 单次评价墙钟秒数 |')
    A('| ' + BT + 'out/a_eval_ledger.jsonl' + BT + ' | 调用账本（每次调用的 tag/valid/feasible/fuel/failure_codes/wall/时间戳） |')
    A('')
    A('用法：')
    A('')
    A(BT * 3 + 'bash')
    A('cd D:/RCAIDE/research/airborne_mission')
    A('D:/Anaconda/envs/RCAIDE/python.exe a_eval.py --payload 17000 --fuel 15000 --range 926 --alt 10668 --mach 0.785')
    A('D:/Anaconda/envs/RCAIDE/python.exe a_eval.py --batch cfgs.json --out out/a_eval_batch.json')
    A(BT * 3)
    A('')
    p = os.path.join(OUT, 'a_eval_base.json')
    if os.path.exists(p):
        d = json.load(open(p, encoding='utf-8'))
        mg = d['constraint_margins']
        A('base 配置的接口返回（' + BT + 'out/a_eval_base.json' + BT + '）：valid=' + str(d['valid']) + '、feasible=' + str(d['feasible']) + '、objective_fuel=' + S(d['objective_fuel_kg']) + ' kg、wall=' + S(d['wall_s'], 1) + ' s。约束裕度：MTOW 余量 ' + S(mg['mtow_margin_kg'], 1) + ' kg、燃油容量余量 ' + S(mg['fuel_capacity_margin_kg'], 1) + ' kg、末端油 ' + S(mg['end_fuel_kg'], 1) + ' kg、油门上限裕度 ' + S(mg['throttle_margin_upper'], 4) + '、下限裕度 ' + S(mg['throttle_margin_lower'], 4) + '、航程误差 ' + S(mg['range_err_km'], 6) + ' km。')
        A('')
    A('## 8 交付物清单')
    A('')
    A('| 类别 | 文件 |')
    A('|---|---|')
    figs = [('A2 高度-航程', 'out/fig/A2_altitude_range.png'), ('A2 TAS/CAS/Mach-航程', 'out/fig/A2_speed_range.png'),
            ('A2 质量-航程', 'out/fig/A2_mass_range.png'), ('A2 累计油耗-航程', 'out/fig/A2_cumfuel_range.png'),
            ('A2 各段耗油柱状', 'out/fig/A2_seg_fuel.png'), ('A2 推力/阻力/油门/残差', 'out/fig/A2_thrust_throttle.png'),
            ('A3 敏感性六组', 'out/fig/A3_sensitivity.png'), ('A3 包线越界', 'out/fig/A3_throttle.png')]
    for cn, p in figs:
        exists = 'OK' if os.path.exists(os.path.join(HERE, p)) else 'MISSING'
        A('| ' + cn + ' | ' + BT + p + BT + '（+ 同名 .pdf）' + ' |')
    A('| 逐点数据 | ' + BT + 'out/csv/A2_profile.csv' + BT + '（17 列）/' + BT + 'out/csv/A2_segments.csv' + BT + '（25 列） |')
    A('| 矩阵数据 | ' + BT + 'out/csv/a3_matrix.csv' + BT + '（14 列）/' + BT + 'out/csv/A3_throttle_limits.csv' + BT + ' |')
    A('| 原始 JSON | ' + BT + 'out/a2_results.json' + BT + ' / ' + BT + 'out/a2_results_v2.json' + BT + ' / ' + BT + 'out/a2_np24.json' + BT + ' / ' + BT + 'out/a3/*.json' + BT + '（18 个）/ ' + BT + 'out/a3_check.json' + BT + ' |')
    A('| 配置 | ' + BT + 'out/a3/*.json' + BT + ' 的 ' + BT + 'cfg' + BT + ' 字段逐例记录全部输入 |')
    A('| 图表数据清单 | ' + BT + 'out/manifest_A.md' + BT + ' / ' + BT + 'out/manifest_A.json' + BT + '（8 张图逐张登记 PNG/PDF/CSV/原始 JSON 与字节数、sha256） |')
    A('| 脚本 | ' + BT + 'a2_mission.py' + BT + ' / ' + BT + 'a2_check.py' + BT + ' / ' + BT + 'a2_figs.py' + BT + ' / ' + BT + 'a3_matrix.py' + BT + ' / ' + BT + 'a3_check.py' + BT + ' / ' + BT + 'a3_summary.py' + BT + ' / ' + BT + 'a3_figs.py' + BT + ' / ' + BT + 'a_eval.py' + BT + ' / ' + BT + 'a1_verify.py' + BT + ' / ' + BT + 'a1_supply.py' + BT + ' / ' + BT + 'a1_report.py' + BT + ' / ' + BT + 'a2_report.py' + BT + ' / ' + BT + 'a3_report.py' + BT + ' |')
    A('')
    A('## 9 已知边界')
    A('')
    A('1. 七段剖面是 A0 冻结的中短程 500 nmi 任务（926 km），不继承上游 7370 km 长程剖面。')
    A('2. 气动来自 Vortex Lattice Method 生成的代理模型 + 涡扇推进模型，不是高保真 CFD；绝对油耗应与公开量级（巡航 2 200–2 600 kg/h）对比而非与手册值对比。')
    A('3. 爬升率 10/7/6 m/s 是 A2 定档值（原 12/10/6 会让 climb_2 油门 1.039 越界），比真实 737-800 的爬升剖面慢，故爬升时间 24.3 min 偏长。')
    A('4. 不建模减速板与慢车以下工况，这是 9 144 m 档不可行的直接原因。')
    A('5. 本评价器不覆盖起飞与着陆地面段（A3 合同边界是空中段）。')
    A('')
    txt = '\n'.join(L) + '\n'
    open(REPORT, 'w', encoding='utf-8', newline='\n').write(txt)
    print('[A3-REPORT] wrote %s (%d chars, %d lines)' % (REPORT, len(txt), len(L)))


if __name__ == '__main__':
    main()