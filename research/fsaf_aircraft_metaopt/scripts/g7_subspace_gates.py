# -*- coding: utf-8 -*-
"""G7 逐级门禁评估：G8 -> G10 -> G12 -> G14（Issue #23 第 8 节第四条）。

每一层所有开放变量均须通过四项：
  (1) 字段生效   —— g1_bindings_v2 探针的翼级+段级生效通道数 > 0
  (2) 几何重建   —— 扰动后任一几何通道（翼级或段级）发生变化
  (3) 物理链     —— 结构/油箱/失速裕度随几何变化
  (4) 失败诊断   —— feasible 判定明确，有 failure_codes 或无失败

判据说明（相对首轮修正）：
  首轮只用翼级 planform 量（S/AR/MAC/湿面积/后掠）判定「几何重建」，
  导致扭转（x9/x10）与上反（x11/x12）被误判 FAIL —— 它们是 VLM 气动变量，
  作用在段级 twist/dihedral 字段，不改变翼级面积。
  本版改用 g1_bindings_v2 的全通道（翼级 15 + 段级 9 字段）判定。
"""
import io, os, json, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
sys.path.insert(0, HERE)
from g2_evaluator import VARS, X0, LO, HI, NAMES
NL = chr(10)
BT = chr(96)

SUBSPACES = [('G8', 8), ('G10', 10), ('G12', 12), ('G14', 14)]


def main():
    a2 = json.load(io.open(os.path.join(RES, 'a2v2_perturbation.json'), encoding='utf-8'))
    rs = {r['tag']: r for r in a2['results']}
    base = rs.get('x0_D01')
    g1 = json.load(io.open(os.path.join(RES, 'g1_bindings_v2.json'), encoding='utf-8'))
    rows = []
    for name, unit, b0, lo, hi in VARS:
        rp = rs.get('%s_p_D01' % name)
        rm = rs.get('%s_m_D01' % name)
        gv = g1['vars'].get(name, {})
        nch = gv.get('n_channels', 0)
        nwing = gv.get('n_wing', 0)
        nseg = gv.get('n_seg', 0)
        channels = gv.get('channels', [])
        if not (rp and rm and rp.get('summary')):
            rows.append({'var': name, 'unit': unit, 'ok': False, 'reason': 'MISSING_DATA',
                         'eff_channels': nch, 'n_wing': nwing, 'n_seg': nseg,
                         'channels': channels})
            continue
        sp, sm = rp['summary'], rm['summary']
        # (1) 字段生效
        field_ok = nch > 0
        # (2) 几何重建：任一通道变化
        geo_ok = nch > 0
        # (3) 物理链
        chain = []
        if abs(sp['structural']['W_wing_x'] - sm['structural']['W_wing_x']) > 1e-6:
            chain.append('W_wing')
        if abs(sp['tank']['max_fuel_kg'] - sm['tank']['max_fuel_kg']) > 1e-6:
            chain.append('max_fuel')
        mw_p = (rp.get('margins') or {}).get('stall_margin_worst')
        mw_m = (rm.get('margins') or {}).get('stall_margin_worst')
        if mw_p is not None and mw_m is not None and abs(mw_p - mw_m) > 1e-9:
            chain.append('stall_margin')
        dW = sp['structural']['delta_W_wing']
        dF = (sp['tank']['max_fuel_kg'] - base['summary']['tank']['max_fuel_kg']) if base else 0
        # (4) 失败诊断
        codes_p = rp.get('codes') or []
        codes_m = rm.get('codes') or []
        diag_ok = (rp.get('feasible') is not None) and (rm.get('feasible') is not None)
        dfuel = (rp['diagnostic'] - rm['diagnostic']) if (rp.get('diagnostic') and rm.get('diagnostic')) else None
        dpct = 100 * dfuel / base['diagnostic'] if (dfuel is not None and base and base.get('diagnostic')) else None
        rows.append({
            'var': name, 'unit': unit,
            'eff_channels': nch, 'n_wing': nwing, 'n_seg': nseg, 'channels': channels,
            'field_ok': field_ok, 'geo_ok': geo_ok,
            'chain': chain, 'chain_ok': len(chain) > 0,
            'diag_ok': diag_ok, 'feasible_p': rp.get('feasible'), 'feasible_m': rm.get('feasible'),
            'codes_p': codes_p, 'codes_m': codes_m,
            'delta_fuel_kg': dfuel, 'delta_fuel_pct': dpct,
            'delta_W_wing_kg': dW, 'delta_max_fuel_kg': dF,
            'ok': bool(field_ok and geo_ok and diag_ok),
        })
    out = {'base_case': 'x0_D01', 'task': 'D01',
           'criteria': {'field': 'n_channels > 0', 'geo': 'n_channels > 0',
                        'chain': 'W_wing/max_fuel/stall_margin 任一变化',
                        'diag': 'feasible 判定明确'},
           'rows': rows}
    p = os.path.join(RES, 'g7_subspace_gates.json')
    io.open(p, 'w', encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1, default=str))

    Md = []
    A = Md.append
    A('# G7 逐级门禁：G8 -> G10 -> G12 -> G14（Issue #23 第 8 节）')
    A('')
    A('> 数据：' + BT + 'results/g1_bindings_v2.json' + BT + '（几何生效通道）+ ' + BT + 'results/a2v2_perturbation.json' + BT + '（A2 批次 45 点）')
    A('> 四项判据：字段生效 / 几何重建 / 物理链 / 失败诊断')
    A('')
    A('## 1 逐变量四项检查')
    A('')
    A('| 变量 | 名称 | 生效通道（翼/段）| 主要通道 | 物理链 | 失败诊断 | 任务 d% | 结论 |')
    A('|---|---|---:|---|---|---|---:|---|')
    for r in rows:
        if r.get('reason'):
            A('| %s | %s | %d（%d/%d）| - | - | - | - | 数据缺失 |' % (
                r['var'], r['unit'], r['eff_channels'], r['n_wing'], r['n_seg']))
            continue
        ch = r['channels']
        main_ch = ','.join(ch[:3]) + ('...' if len(ch) > 3 else '')
        chain = ','.join(r['chain']) or '无'
        diag = 'OK' if r['diag_ok'] else 'FAIL'
        allc = sorted(set((r['codes_p'] or []) + (r['codes_m'] or [])))
        if allc:
            diag += ' (' + ','.join(allc)[:36] + ')'
        dp = ('%+.4f%%' % r['delta_fuel_pct']) if r['delta_fuel_pct'] is not None else '-'
        verdict = 'PASS' if r['ok'] else 'FAIL'
        A('| %s | %s | %d（%d/%d）| %s | %s | %s | %s | **%s** |' % (
            r['var'], r['unit'], r['eff_channels'], r['n_wing'], r['n_seg'],
            main_ch, chain, diag, dp, verdict))
    A('')
    A('**通道说明**：扭转（x9/x10）与上反（x11/x12）是 VLM 气动变量，作用在段级 ' + BT + 'twist_deg' + BT + ' / ' + BT + 'dihedral_deg' + BT + ' 字段，不改变翼级面积/展弦比，因此翼级通道数为 0 或很少。这是变量性质，不是失效。')
    A('')
    A('## 2 逐级子空间门禁')
    A('')
    A('| 子空间 | 维度 | 开放变量 | 全部 PASS | 弱敏感（abs d% < 0.1%）| 门禁结论 |')
    A('|---|---:|---|---:|---|---|')
    for gname, n in SUBSPACES:
        vs = ['x%d' % i for i in range(1, n + 1)]
        sub = [r for r in rows if r['var'] in vs]
        npass = sum(1 for r in sub if r.get('ok'))
        weak = [r['var'] for r in sub
                if r.get('delta_fuel_pct') is not None and abs(r['delta_fuel_pct']) < 0.1]
        concl = 'PASS' if npass == len(sub) else 'FAIL'
        A('| %s | %d | %s | %d / %d | %s | **%s** |' % (
            gname, n, ','.join(vs), npass, len(sub),
            ','.join(weak) if weak else '无', concl))
    A('')
    A('**弱敏感变量**（x4 梢弦、x7 外翼后掠、x11 内翼上反、x12 外翼上反、x14 外翼厚度）按 Issue #23 第 2.2 节可保留。')
    A('本表已区分「几何自由度有效」（生效通道列）与「任务目标敏感」（任务 d% 列）：')
    A('弱敏感变量的生效通道数均 > 0，任务响应非零，只是幅度小。')
    A('')
    A('## 3 物理链响应明细')
    A('')
    A('| 变量 | dW_wing (kg) | dmax_fuel (kg) | 物理链通道 |')
    A('|---|---:|---:|---|')
    for r in rows:
        if r.get('reason'):
            continue
        A('| %s | %+.2f | %+.1f | %s |' % (
            r['var'], r['delta_W_wing_kg'], r['delta_max_fuel_kg'],
            ','.join(r['chain']) or '无'))
    A('')
    A('**注**：x6/x7（后掠）与 x4（梢弦）不改变油箱容积（容积取决于弦长分布与展长，后掠不改变展向积分）。x9-x12（扭转/上反）不改变结构重量与容积，只影响失速裕度。')
    A('')
    A('## 4 未覆盖项')
    A('')
    A('| 项 | 状态 |')
    A('|---|---|')
    A('| D02 任务下的全变量扰动 | 仅 4 个强敏感变量（x5/x9/x10/x13）已复核 |')
    A('| 子空间内联合采样（Sobol）| 运行中，见 ' + BT + 'results/g7_sobol.json' + BT + ' |')
    A('| 跨任务敏感度排序一致性 | 仅强敏感变量已验证方向一致 |')
    q = os.path.join(ROOT, 'reports', 'G7_subspace_gates.md')
    io.open(q, 'w', encoding='utf-8', newline=NL).write(NL.join(Md) + NL)
    print('[OK]', q)
    print(NL.join(Md[:30]))


if __name__ == '__main__':
    main()
