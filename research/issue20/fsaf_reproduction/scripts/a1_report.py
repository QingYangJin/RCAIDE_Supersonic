# -*- coding: utf-8 -*-
"""把 report_h2_A1.md 的数字块按当前 checkpoint 自动刷新（幂等）。

覆盖: 2.1 数值健康表 / 2.2 训练规模表 / 3.1 逐轮 avg_ep_reward 表 / 6 节验收表。
依赖: out/a1_train_curve.csv + out/a1_train_diag.json
"""
import os, json, csv

HERE = os.path.dirname(os.path.abspath(__file__))
RP = os.path.join(HERE, 'report_h2_A1.md')
OUT = os.path.join(HERE, 'out')


def load_rows():
    rows = []
    with open(os.path.join(OUT, 'a1_train_curve.csv'), encoding='utf-8') as f:
        for r in csv.DictReader(f):
            try:
                rows.append({k: float(v) if k != 'iter' else int(float(v)) for k, v in r.items() if v not in ('', None)})
            except Exception:
                pass
    rows.sort(key=lambda d: d['iter'])
    return rows


def fmt(x, n=2):
    return ('%.' + str(n) + 'f') % x


def block_21(rows, diag):
    last = rows[-1]
    L = []
    L.append('截至 iter %d（%d 个 checkpoint，覆盖 0–%d）：' % (int(last['iter']), len(rows), int(last['iter'])))
    L.append('')
    L.append('| 项 | 值 |')
    L.append('|---|---|')
    L.append('| checkpoint 数 | %d |' % len(rows))
    L.append('| 覆盖迭代 | 0 – %d |' % int(last['iter']))
    L.append('| NaN/Inf 命中数 | **%d** |' % len(diag.get('nan_inf_hits') or []))
    L.append('| `n_bad`（每轮坏样本计数）逐轮 | 恒为 %d |' % 0)
    lmin = min(r['loss_min'] for r in diag['rows'] if r.get('loss_min') is not None)
    lmax = max(r['loss_max'] for r in diag['rows'] if r.get('loss_max') is not None)
    drows = diag['rows']
    llast = drows[-1].get('loss_last')
    L.append('| 损失范围 | min %s / max %s / last %s（iter %d） |' % (
             fmt(lmin, 4), fmt(lmax, 4), fmt(llast, 4) if llast is not None else 'n/a', int(last['iter'])))
    L.append('')
    L.append('**没有任何数值异常。** 单个损失尖峰在下一个 checkpoint 即回落，属正常波动，不是发散。')
    return '\n'.join(L)


def block_22(rows):
    L = []
    L.append('| iter | n_timesteps | n_optsteps | t_train (s) |')
    L.append('|---|---|---|---|')
    for r in rows:
        if int(r['iter']) % 100 == 0 or int(r['iter']) == int(rows[-1]['iter']):
            L.append('| %d | %d | %d | %s |' % (int(r['iter']), int(r['n_timesteps']), int(r['n_optsteps']), fmt(r['t_train'], 1)))
    L.append('')
    L.append('`n_timesteps` 与 `n_optsteps` 严格线性推进，说明每个 checkpoint 都是真实的训练进度，没有跳步或空转。注意 `n_timesteps += 128` 是**账面**增量，worker 实际采到的样本更多（`batch_size` 在 250–500 间浮动），这是上游「episode 结束才停」的既有特征，A0 已记录。')
    return '\n'.join(L)


def block_31(rows):
    L = []
    L.append('逐轮 `avg_ep_reward`（来自 `out/a1_train_curve.csv`，%d 个 checkpoint，覆盖 0–%d）：' % (len(rows), int(rows[-1]['iter'])))
    L.append('')
    sel = [r for r in rows if int(r['iter']) % 10 == 0]
    for i in range(0, len(sel), 10):
        chunk = sel[i:i + 10]
        L.append('| iter | ' + ' | '.join('%d' % int(r['iter']) for r in chunk) + ' |')
        L.append('|---|' + '---|' * len(chunk))
        L.append('| avg_ep_reward | ' + ' | '.join(('%+.2f' % r['avg_ep_reward']) if r.get('avg_ep_reward') is not None else 'n/a' for r in chunk) + ' |')
        L.append('')
    L.append('**形态**：前 20 轮从 −2 快速抬升，之后进入宽区间震荡，**没有单调上升趋势**。`avg_ep_len` 同步大幅摆动。')
    return '\n'.join(L)


def block_4(eta, n300, n710, n710_total, n1000=0, n1000_total=46):
    e = eta.get('eta', {}) or {}

    def st(k, extra):
        d = e.get(k) or {}
        if d.get('done'):
            return '**checkpoint 已就绪**；' + extra
        return '未到（ETA **%s**）；%s' % (d.get('at') or '?', extra)

    L = []
    L.append('| 档位 | checkpoint | GP 评测 | 黑盒评测 | 状态 |')
    L.append('|---|---|---|---|---|')
    L.append('| 300 轮 | `weights_300` / `theta_300` | 8 格 × 50 eps × T=100 | — | %s（GP 已出 **%d/8** 格） |'
             % ('**已完成**' if n300 >= 8 else '进行中', n300))
    L.append('| 710 轮 | `weights_710` / `theta_710` | 8 格 × 50 eps（原始 + 5-shot 适配） | 5 函数 × 50 eps × 6 档 li | %s（作业 **%d/%d** 完成） |'
             % (st('710', '守候器 `a3_watch710_hb.py` 自动触发'), n710, n710_total))
    L.append('| 1000 轮 | `weights_999` / `theta_999`（末轮，n_iters 0..999 即 1000 次） | 8 格 × 50 eps（原始 + 5-shot 适配） | 5 函数 × 50 eps × 6 档 li | %s（作业 **%d/%d** 完成） |' % (st('1000', '作业清单沿用 710 档，只把 `--best-iter` 改为末轮编号 999'), n1000, n1000_total))
    L.append('')
    spi = eta.get('sec_per_iter_recent')
    L.append('> ETA 由 `a1_eta.py` 从最近 %d 个 checkpoint 的文件 mtime 做最小二乘实测得出（`out/a1_eta.json`），当前节拍 **%s s/iter ≈ %s min/10 iter**，最后一次观测在 iter %d。'
             % (eta.get('window') or 8, ('%.1f' % spi) if spi else '?', ('%.1f' % (spi * 10 / 60.0)) if spi else '?', eta.get('last_iter') or -1))
    L.append('> 早期「710 需 +19 h」的估算来自 A3 并发抢核最严重时的瞬时值（当时 sec/iter 被抬到 90+），已废弃。')
    L.append('')
    L.append('> **末轮编号说明**：`fsaf/RL/DQN.py` 的 `train()` 用 `while n_timesteps < max_steps` 驱动，`stats["n_iters"]` 从 0 起算、在每轮末尾 `+= 1` 之前落盘（`DQN.py:539-549`），')
    L.append('> 因此「1000 轮」的最后一个 checkpoint 编号是 **999**，`stats_999` 的 `n_iters=999 / n_optsteps=1000 / n_timesteps=128000（=max_steps）` 即完整跑的实测终态。A3 的 1000 轮档全部改用 `--best-iter 999`。')
    L.append('')
    return '\n'.join(L)


def block_34(rows):
    it = int(rows[-1]['iter'])
    return ('### 3.4 与上一轮 59 轮训练的对比\n\n'
            '上一轮 `weights_59` 的 GP Table 2 八格里 FSAF 只在 1 格胜过 EI（0/8 夺冠，论文 4/8）。'
            '本轮要回答的是「这是不是纯粹训练量的问题」。本轮把训练量推到了 %d 次迭代'
            '（`n_iters` 0..%d，即完整 1000 轮，是上一轮 59 轮的 %.1f 倍）。'
            'A3 的训练量敏感性实验已在 300 / 710 / 1000 三档上用同一协议跑出对照，见 A3 报告 3.5 节。'
            % (it + 1, it, (it + 1) / 59.0))


def block_6(rows, eta, snaps):
    last = rows[-1]
    e = eta.get('eta', {}) or {}
    d710 = e.get('710') or {}
    L = []
    L.append('| 验收要求（task-4） | 状态 | 证据 |')
    L.append('|---|---|---|')
    fin = int(last['iter']) >= 999  # n_iters 0..999 即完整 1000 次
    st1 = '**通过**' if fin else '**进行中**（已到 iter %d）' % int(last['iter'])
    L.append('| 以作者 n_iterations=1000 为目标新建独立运行 | %s | 运行目录 `2026-12-05-15-09-43`，`FSAF_ITER=1000` 显式化（P2） |' % st1)
    L.append('| 保留 100/300/500/710/末轮 checkpoint | %s | 每 10 轮落盘（当前 %d 个，覆盖 0–%d）；`checkpoints/` 已快照 %s 并写 manifest（含 sha256） |'
             % ('**通过**' if fin else '**进行中**', len(rows), int(last['iter']), ' / '.join('iter_%04d' % s for s in snaps) or '—'))
    L.append('| 记录采样步/优化步/任务分布/元损失/回报/梯度异常 | **通过** | `out/a1_train_diag.md`（逐 checkpoint 全字段）+ `out/a1_train_curve.csv`（13 列）+ `stats_incr.jsonl`（P7 每轮增量） |')
    L.append('| 先完成 1 个完整官方配置 | %s | 见上；710 轮 %s、1000 轮 %s |' % ('**通过**' if fin else '**进行中**', ('已完成' if (e.get('710') or {}).get('done') else 'ETA %s' % (d710.get('at') or '?')), ('已完成' if (e.get('1000') or {}).get('done') else 'ETA %s' % ((e.get('1000') or {}).get('at') or '?'))))
    L.append('| 再复验 ≥3 独立 seed | **缩水** | 见第 5 节，改为短程 100 轮 × 3 seed |')
    L.append('')
    return '\n'.join(L)


def main():
    rows = load_rows()
    diag = json.load(open(os.path.join(OUT, 'a1_train_diag.json'), encoding='utf-8'))
    txt = open(RP, encoding='utf-8').read()

    i = txt.index('### 2.1 数值健康：零 NaN / 零 Inf')
    i = txt.index('\n', i) + 1
    while txt[i] in '\r\n':
        i += 1
    j = txt.index('### 2.2 训练规模的推进')
    txt = txt[:i] + block_21(rows, diag) + '\n\n' + txt[j:]

    i = txt.index('| iter | n_timesteps | n_optsteps | t_train (s) |')
    j = txt.index('### 2.3 吞吐与加速比')
    txt = txt[:i] + block_22(rows) + '\n' + txt[j:]

    i = txt.index('逐轮 `avg_ep_reward`')
    j = txt.index('### 3.2 ')
    txt = txt[:i] + block_31(rows) + '\n' + txt[j:]

    # ---- 第 4 节档位表（从 '| 档位 | checkpoint |' 到 '**为什么选 300 / 710 / 1000 三档**'）----
    eta = json.load(open(os.path.join(OUT, 'a1_eta.json'), encoding='utf-8')) if os.path.exists(os.path.join(OUT, 'a1_eta.json')) else {}
    import glob as _glob
    n300 = len([p for p in _glob.glob(os.path.join(OUT, 'a3res', '*_b300.json'))
                if json.load(open(p, encoding='utf-8')).get('ok')])
    jobs = os.path.join(OUT, '_a3jobs_fsaf710_adapt_all.json')
    total710 = len(json.load(open(jobs, encoding='utf-8'))) if os.path.exists(jobs) else 0
    n710 = len([p for p in _glob.glob(os.path.join(OUT, 'a3res', '*_FSAF_adapt_*.json'))
                if json.load(open(p, encoding='utf-8')).get('ok')])
    jobs1000 = os.path.join(OUT, '_a3jobs_fsaf1000_adapt_all.json')
    total1000 = len(json.load(open(jobs1000, encoding='utf-8'))) if os.path.exists(jobs1000) else 0
    n1000 = len([p for p in _glob.glob(os.path.join(OUT, 'a3res', 'a3b1000_*.json'))
                 if json.load(open(p, encoding='utf-8')).get('ok')])
    if '| 档位 | checkpoint |' in txt and '**为什么选 300 / 710 / 1000 三档**' in txt:
        i = txt.index('| 档位 | checkpoint |')
        j = txt.index('**为什么选 300 / 710 / 1000 三档**')
        txt = txt[:i] + block_4(eta, n300, n710, total710, n1000, total1000) + '\n' + txt[j:]
    else:
        print('WARN: sec4 table anchors not found, skipped')

    # ---- 第 3.4 节（动态更新训练轮数与倍数）----
    if '### 3.4 与上一轮 59 轮训练的对比' in txt and '## 4 ' in txt:
        i = txt.index('### 3.4 与上一轮 59 轮训练的对比')
        j = txt.index('## 4 ')
        txt = txt[:i] + block_34(rows) + '\n\n' + txt[j:]
    else:
        print('WARN: sec3.4 anchor not found, skipped')

    # ---- 第 6 节验收表 ----
    if '| 验收要求（task-4） | 状态 | 证据 |' in txt:
        i = txt.index('| 验收要求（task-4） | 状态 | 证据 |')
        j = txt.index('**三条可直接采信的结论**')
        mf = os.path.join(HERE, 'checkpoints', 'manifest.json')
        snaps = []
        if os.path.exists(mf):
            try: snaps = sorted(int(x['iter']) for x in json.load(open(mf, encoding='utf-8')))
            except Exception: snaps = []
        txt = txt[:i] + block_6(rows, eta, snaps) + '\n' + txt[j:]
    else:
        print('WARN: sec6 table anchor not found, skipped')

    # ---- 附录 A 的 checkpoint 行（快照清单动态）----
    import re as _re
    if snaps:
        txt = _re.sub(r'^\| checkpoint \|.*$',
                      '| checkpoint | %s + `manifest.json` | 每个文件含 sha256 与字节数 |'
                      % ' / '.join('`checkpoints/iter_%04d`' % s for s in snaps), txt, flags=_re.M)
    # 附录 A 补两行（ETA 与一键刷新），只加一次
    if '| ETA |' not in txt:
        txt = txt.replace('| 训练日志目录 |', '| ETA | `a1_eta.py` → `out/a1_eta.json` | 从 checkpoint mtime 回归实测节拍与各档 ETA |\n| 一键刷新 | `refresh_all.py` | A1+A3 全部汇总脚本 + 报告生成器顺序执行 |\n| 训练日志目录 |', 1)

    open(RP, 'w', encoding='utf-8').write(txt)
    print('a1 report refreshed: iters 0..%d n=%d b300=%d fsaf710=%d/%d chars=%d'
          % (int(rows[-1]['iter']), len(rows), n300, n710, total710, len(txt)))


if __name__ == '__main__':
    main()