"""Render the P5 B-line per-batch markdown report from audit JSONs."""
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
VAL = ROOT / 'validation'


def rj(p):
    return json.loads(p.read_text(encoding='utf-8'))


def table(headers, rows):
    out = ['| ' + ' | '.join(str(h) for h in headers) + ' |',
           '| ' + ' | '.join('---' for _ in headers) + ' |']
    for r in rows:
        out.append('| ' + ' | '.join(str(x) for x in r) + ' |')
    return '\n'.join(out)


def main():
    plan = rj(VAL / 'p5_b_plan.json')
    audits = {}
    for i in (1, 2, 3):
        p = VAL / ('p5_b_batch%d.json' % i)
        if p.exists():
            audits[i] = rj(p)
    if not audits:
        raise SystemExit('no batch audits yet')
    latest_i = max(audits)
    latest = audits[latest_i]
    cs = latest['cumulative_summary']
    ta = latest['target']
    rt = latest['runtime']
    res = rj(VAL / 'p5_b_resources.json') if (VAL / 'p5_b_resources.json').exists() else None
    L = []
    L.append('# P5 B 线 补充设计覆盖诊断 — 逐批汇总（自动生成）')
    L.append('')
    L.append('- 生成时间：%s' % datetime.now().astimezone().isoformat(timespec='seconds'))
    L.append('- 计划冻结：%s（事前；批次顺序未按结果重排）' % plan['frozen_at'])
    L.append('- 模型/指纹：`transport-tutorial-v0.3` / `%s`' % plan['metadata_fingerprint'])
    L.append('- 设计池：`validation/p5_designs.csv` 51 个 = H(focused) 32 + G(global) 16 + P(paired_x15) 3；未用 holdout。')
    L.append('- 已完成批次：%s；累计任务：%s' % (', '.join('B%d' % k for k in sorted(audits)), ', '.join(latest['cumulative_tasks'])))
    L.append('- 审计：passed=%s；新跑 summary=%d；累计应跑 new job=%d；缺失=%d；失败=%d' % (
        latest['audit']['passed'], latest['audit']['n_new_summaries'], latest['audit']['n_expected_new_cumulative'],
        latest['audit']['missing_cumulative'], latest['audit']['n_failures']))
    L.append('')
    L.append('## 1. 逐批新增（只计新 job；上游 7 条 cited 单列）')
    bh = ['批次', '任务', '新 job', '完成', '新增可行', 'SOLVED 不可行', 'ERROR', '缺失', '新跑可行率', 'cited 可行', '审计']
    br = []
    for k in sorted(audits):
        b = audits[k]['batch_summary']; oc = b['outcome_counts']
        infeas = oc.get('SOLVED', 0) - b['feasible_new']
        br.append(['B%d' % k, ','.join(b['tasks']), b['expected_new_jobs'], b['completed_new'], b['feasible_new'],
                   infeas, oc.get('ERROR', 0), b['missing'],
                   '%.1f%%' % (100.0 * b['feasible_new'] / max(1, b['completed_new'])),
                   b['cited_feasible'], audits[k]['audit']['passed']])
    L.append(table(bh, br))
    L.append('')
    L.append('## 2. 累计按任务（含 7 条上游 cited；目标 LHS48 ≥10 可行）')
    hh = ['任务', '新跑完成', '新跑可行', '引用可行', '51池可行', 'LHS48可行', 'LHS48可行率', 'H可行', 'G可行', 'H率', 'G率', '缺口', '达标']
    hr = []
    for t in latest['cumulative_tasks']:
        b = cs['by_task'][t]; st = b['strata']
        hr.append([t, b['completed_new'], b['new_feasible'], b['cited_feasible'], b['feasible_all51'],
                   b['feasible_lhs48'], '%.1f%%' % (100 * b['feasible_rate_lhs48']),
                   st['focused']['feasible'], st['global']['feasible'],
                   '%.1f%%' % (100 * st['focused']['rate']), '%.1f%%' % (100 * st['global']['rate']),
                   b['gap_lhs48'], 'YES' if b['target10_lhs48'] else 'no'])
    L.append(table(hh, hr))
    L.append('')
    L.append('- 达标：%s；未达标：%s；min LHS48=%d；all_covered_tasks_meet=%s' % (
        ','.join(ta['tasks_meeting_lhs48']) or '-', ','.join(ta['tasks_not_meeting_lhs48']) or '-',
        ta['min_feasible_lhs48'], ta['all_covered_tasks_meet_lhs48']))
    L.append('- 目标口径：每任务在 LHS 补充池 H+G（48 设计）内 ≥10 个可行；含 paired 的 51 池口径见 `feasible_all51`。')
    L.append('')
    L.append('## 3. 分层可行率（累计；定向诊断，单独报告）')
    sh = ['层', '设计数', '新跑完成', '新跑可行', '引用可行', '可行合计', '可行率']
    sr = []
    for s in ('focused', 'global', 'paired_x15'):
        x = cs['by_stratum'][s]
        sr.append([s, x['n_designs'], x['new_done'], x['new_feasible'], x['cited_feasible'], x['feasible'],
                   '%.1f%%' % (100 * x['rate'])])
    L.append(table(sh, sr))
    L.append('')
    L.append('## 4. 覆盖偏差（可行设计集 vs 51 设计池；事前定义）')
    ch = ['任务', '可行数', '分层TVD', 'H−G (pp)', 'SMD x1', 'SMD x15', '可行 x1 范围', '可行 x15 范围']
    cr = []
    for t in latest['cumulative_tasks']:
        cb = cs['by_task'][t].get('coverage_bias', {})
        if cb.get('n_feasible'):
            cr.append([t, cb['n_feasible'], cb['tvd'], cb['rate_H_minus_G_pp'], cb['smd_x1'], cb['smd_x15'],
                       '%s–%s' % tuple(cb['range_x1']), '%s–%s' % tuple(cb['range_x15'])])
        else:
            cr.append([t, 0, '-', '-', '-', '-', '-', '-'])
    L.append(table(ch, cr))
    L.append('')
    L.append('- 池构成 share：H=32/51, G=16/51, P=3/51；TVD=0.5·Σ|share_feasible−share_pool|；SMD=(mean_feas−mean_pool)/sd_pool（全 51 设计的总体 SD）。')
    L.append('')
    L.append('## 5. 共同可行设计（共同可行设计数）')
    cf = cs['common_feasible']
    L.append('- 累计任务集 %s（%d 任务）：all51=%d，LHS48=%d' % (','.join(cf['tasks']), cf['n_tasks'], cf['count_all51'], cf['count_lhs48']))
    L.append('- counts_by_k（设计在 k 个任务上可行）：%s' % json.dumps(cf['counts_by_k'], ensure_ascii=False))
    if cf['designs']:
        L.append('- 共同可行设计：%s' % ', '.join(cf['designs']))
    if 1 in audits:
        b1c = audits[1]['batch_summary']['common_feasible']
        L.append('- B1 的 S4_06∩S4_07 共同可行：%d（all51），%d（LHS48）；设计：%s' % (
            b1c['count_all51'], b1c['count_lhs48'], ', '.join(b1c['designs']) or '-'))
    L.append('')
    L.append('## 6. 失败码分布（规范化类别：取 ":" 前前缀；同记录可多码）')
    def norm(h):
        c = {}
        for z, n in h.items():
            kk = z.split(':')[0]
            c[kk] = c.get(kk, 0) + n
        return c
    codes = set()
    per = {}
    for k in sorted(audits):
        h = norm(audits[k]['batch_summary']['failure_codes']['new_scope'])
        per[k] = h; codes.update(h)
    cum = norm(cs['failure_codes']['new_scope']); codes.update(cum)
    if codes:
        fh = ['code'] + ['B%d' % k for k in sorted(audits)] + ['累计']
        fr = [[c] + [per[k].get(c, 0) for k in sorted(audits)] + [cum.get(c, 0)] for c in sorted(codes, key=lambda z: -cum.get(z, 0))]
        L.append(table(fh, fr))
    else:
        L.append('- （无失败码）')
    L.append('- 注：带数值的 codes 原始串见 JSON 的 `failure_codes`；不可行记录可同时有多个码（throttle_margin 为主）。')
    L.append('- cited 上游 7 条：%s' % json.dumps(cs['failure_codes']['cited_in_pool'], ensure_ascii=False))
    L.append('')
    L.append('## 7. Mission / VLM / 耗时（仅新跑；cited 单列）')
    mm = cs['mission_vlm']; tm = cs['timing']
    L.append('- 累计新跑：missions=%d，vlm=%d；wall_s n=%d, sum=%s, mean=%s, median=%s, p90=%s, max=%s' % (
        mm['new_missions'], mm['new_vlm'], tm['new_wall_s']['n'], tm['new_wall_s']['sum'], tm['new_wall_s']['mean'],
        tm['new_wall_s']['median'], tm['new_wall_s']['p90'], tm['new_wall_s']['max']))
    L.append('- cited 上游 7 条：missions=%d，vlm=%d' % (mm['cited_missions'], mm['cited_vlm']))
    for k in sorted(audits):
        m = audits[k]['batch_summary']['mission_vlm']; tt = audits[k]['batch_summary']['timing']['new_wall_s']
        L.append('- B%d：missions=%d，vlm=%d，wall n=%s mean=%s median=%s p90=%s' % (
            k, m['new_missions'], m['new_vlm'], tt['n'], tt['mean'], tt['median'], tt['p90']))
    L.append('')
    L.append('## 8. 运行资源 / 时钟（每批开始、worker、内存、完成数）')
    if res:
        rh = ['段', 'workers', 'start', 'end', 'wall_s', 'completed', 'feasible', 'mem start MB', 'mem min MB', 'mem max MB']
        rr = []
        for x in res['runs']:
            if not x.get('finished_at'):
                continue
            rr.append([x['tag'], x['requested_workers'], x['started_at'], x['finished_at'], x['wall_s'],
                       x['completed_new'], x['feasible_new'], x['memory_at_start_mb'],
                       x['memory_min_mb'], x['memory_max_mb']])
        L.append(table(rh, rr))
        L.append('- 初始 Get-Counter 可用内存：19066 MB（12:18:22）→ 18178 MB（12:19:22）→ 17657 MB（12:20:4x）；runner 约每 10–15 s 采样可用物理内存。')
        mmins = [x['memory_min_mb'] for x in res['runs'] if x.get('memory_min_mb') is not None]
        if mmins:
            L.append('- 内存门：<7000 MB 降 worker；<4000 MB 暂停；已结算的 8 worker 段最低可用 %s MB。' % min(mmins))
    L.append('')
    L.append('## 9. 原均匀 LHS 参照（仅对照，不混池）')
    old = plan['old_uniform_lhs_reference']
    L.append('- `validation/p4_coverage_v03.json`：8 个 cover 设计 × 8 任务，%d/%d 可行；按任务 %s' % (
        old['feasible'], old['requests'], json.dumps(old['by_task'], ensure_ascii=False)))
    L.append('- 该 8 设计为原覆盖规则抽取（非纯均匀）；此处只引用为历史参照，定向补充可行率不与它合并。')
    L.append('')
    L.append('## 10. 审计与限制')
    L.append('- p5_audit.py 同逻辑：task/x 对齐表与设计；request_id 唯一；SOLVED 的 CONVERGED、vlm=30×traces、missions=traces、112 点/轨迹、peak=max(last trace) 与 history throttle_max、feasible⇔fuel⇔codes；points sha256；metadata 指纹一致；tables manifest 未变。')
    L.append('- 审计 failures：%d；缺失：%d；指纹一致：%s；表未改：%s' % (
        latest['audit']['n_failures'], latest['audit']['missing_cumulative'],
        latest['audit']['metadata_matches'], latest['audit']['tables_manifest_unchanged']))
    L.append('- 上游 cited 7 条来自 `validation/p5_engine.json`（同 model、x15 核对相同）；上游无完整 17 维 x 与 points 原始文件，只作引用，不进入新跑 x 校验。')
    L.append('- 尚未执行的批次 / 未完成事项：见下。')
    missing_batches = [('B%d' % i) for i in (1, 2, 3) if i not in audits]
    L.append('- 未完成批次：%s' % (','.join(missing_batches) or '无'))
    L.append('- 未做：封存测试、正式排名；未扩到其他设计或 holdout。')
    L.append('')
    bp = VAL / 'p5_b_boundary1.json'
    if bp.exists() and 1 in audits:
        bj = rj(bp)
        L.append('## 11. 边界诊断（B1：S4_06 / S4_07，51 设计池）')
        for t in ('S4_06', 'S4_07'):
            b = bj['tasks'][t]
            L.append('')
            L.append('### %s：可行 %d/%d（new %d + cited %d）' % (t, b['n_feasible'], b['n'], b['feasible_new'], b['feasible_cited']))
            L.append('- 可行范围：x15 %s，x1 %s；可行最大油门 %s，不可行最小油门 %s' % (
                b['throttle']['feasible_range_x15'], b['throttle']['feasible_range_x1'],
                b['throttle']['max_feasible_throttle'], b['throttle']['min_infeasible_throttle']))
            L.append('')
            L.append('| x15 区间 | n | 可行 | 率 |')
            L.append('| --- | --- | --- | --- |')
            for z in b['x15_bins']:
                L.append('| [%s, %s] | %d | %d | %s |' % (z['lo'], z['hi'], z['n'], z['feasible'], ('%.1f%%' % (100 * z['rate'])) if z['rate'] is not None else '-'))
            L.append('')
            L.append('| x1 区间 | n | 可行 | 率 |')
            L.append('| --- | --- | --- | --- |')
            for z in b['x1_bins']:
                L.append('| [%s, %s] | %d | %d | %s |' % (z['lo'], z['hi'], z['n'], z['feasible'], ('%.1f%%' % (100 * z['rate'])) if z['rate'] is not None else '-'))
            L.append('')
            L.append('- 可行设计（按耗油升序）：%s' % '; '.join('%s %s kg (x1 %s, x15 %s, thr %s)' % (
                x['design'], x['fuel_kg'], x['x1'], x['x15'], x['throttle_max']) for x in b['feasible_designs']))
            L.append('- near-miss（不可行、油门最低前 10）：%s' % '; '.join('%s thr %s (x1 %s, x15 %s)' % (
                x['design'], x['throttle_max'], x['x1'], x['x15']) for x in b['near_miss_top']))
        L.append('')
        L.append('- 说明：x15 分层内样本很少，仅描述性边界，非随机抽样推断；全部不可行记录均含 throttle_margin。')
        L.append('')
    (VAL / 'p5_b_report.md').write_text('\n'.join(L) + '\n', encoding='utf-8')
    print('wrote p5_b_report.md with batches', sorted(audits))


if __name__ == '__main__':
    main()
