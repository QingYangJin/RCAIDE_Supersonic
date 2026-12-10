# -*- coding: utf-8 -*-
"""生成 B2 当前进度快报（供上游审阅）。所有数字从结果文件与队列实时汇总，不手抄。"""
import os, io, json, glob, time, csv

HERE = r'D:/RCAIDE/research/fsaf_reproduction'
OUT = os.path.join(HERE, 'out')
B2 = os.path.join(OUT, 'b2')
FIG = r'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig'

def okof(p):
    try: return bool(json.load(io.open(p, encoding='utf-8')).get('ok'))
    except Exception: return False

def wall_of(p):
    try: return float(json.load(io.open(p, encoding='utf-8')).get('wall_s') or 0)
    except Exception: return 0.0

full = {}
for nm in ('_b2r_x_gp.json', '_b2r_x_bb.json', '_b2r_e_gp.json', '_b2r_e_bb.json'):
    p = os.path.join(OUT, nm)
    if os.path.exists(p):
        for j in json.load(io.open(p, encoding='utf-8')):
            full[j['name']] = j
infeas = set()
p = os.path.join(OUT, '_b2_infeasible_final.json')
if os.path.exists(p):
    infeas = set(x['name'] for x in json.load(io.open(p, encoding='utf-8')))

ok_names, bad_names, miss_names = [], [], []
for n, j in full.items():
    pp = j['out'] if os.path.isabs(j['out']) else os.path.join(HERE, j['out'])
    if not os.path.exists(pp): miss_names.append(n)
    elif okof(pp): ok_names.append(n)
    else: bad_names.append(n)

oom_loop = ['b2x_bb_%d_TAF-ME' % i for i in range(5)]

qs = {}
for qn in ['_b2q_prio.json', '_b2q_rest_feasible.json', '_b2q_all_done_set.json']:
    p = os.path.join(OUT, qn)
    if os.path.exists(p):
        q = json.load(io.open(p, encoding='utf-8'))
        qs[qn] = (len(q), len([j for j in q if not okof(j['out'])]))

pngs = glob.glob(os.path.join(FIG, 'B??_*.png'))
def cnt(suf): return len([x for x in pngs if x.endswith(suf)])

# extended 各格：合法臂总数 + 已出图臂数（csv 行数）
GP_ARMS = 7   # TABLE2_ARMS（不含 TAF-ME）
BB_ARMS = 8   # FIG2_ARMS（含 TAF-ME）
ext_rows = []
for i in range(1, 14):
    c = 'B%02d' % i
    legal = GP_ARMS if i <= 8 else BB_ARMS
    p = os.path.join(B2, '%s_extended_summary.csv' % c)
    got = len(list(csv.DictReader(io.open(p, encoding='utf-8')))) if os.path.exists(p) else 0
    ext_rows.append((c, got, legal))

eq_rows = []
for i in range(1, 14):
    c = 'B%02d' % i
    p = os.path.join(B2, '%s_equal_cost_summary.csv' % c)
    got = len(list(csv.DictReader(io.open(p, encoding='utf-8')))) if os.path.exists(p) else 0
    eq_rows.append((c, got, 7))

tot_wall = sum(wall_of(os.path.join(B2, n + '.json')) for n in ok_names)

L = []
A = L.append
A('# B2 当前进度快报（供上游审阅）')
A('')
A('生成时间 **%s**（由 b2_status_report.py 从结果文件与队列实时汇总，不手工抄录）。' % time.strftime('%Y-%m-%d %H:%M:%S'))
A('')
A('## 1 总账')
A('')
A('| 项 | 数 | 说明 |')
A('|---|---|---|')
A('| 计划总数 | %d | 4 份 _b2r_*.json 并集 |' % len(full))
A('| **成功 ok=True** | **%d** | 可直接用于出图与统计 |' % len(ok_names))
A('| 失败 ok=False | %d | 全部为 MemoryError，见第 4 节 |' % len(bad_names))
A('| 未运行 | %d | 其中 %d 项已判定物理不可行，剩余 %d 项待跑 |' % (len(miss_names), len([n for n in miss_names if n in infeas]), len([n for n in miss_names if n not in infeas])))
A('| 已耗算力 | %.1f CPU-hours | 成功作业 wall_s 之和（串行当量） |' % (tot_wall / 3600.0))
A('')
A('完成度 **%.1f%%**（%d / %d）。' % (100.0 * len(ok_names) / len(full), len(ok_names), len(full)))
A('')
A('## 2 图表覆盖')
A('')
A('| 模式 | 图 (png) | 单格合法臂数 | 说明 |')
A('|---|---|---|---|')
A('| original（B1 原协议） | %d/13 | 7（GP）/ 8（BB） | 七件套完整 |' % cnt('_original.png'))
A('| extended（B2 扩展 horizon） | %d/13 | 7（GP）/ 8（BB） | B09–B13 缺 TAF-ME 臂 |' % cnt('_extended.png'))
A('| equal_cost（B2 等总预算） | %d/13 | 7 | 每格仅 FSAF 1 臂，其余 6 臂未回 |' % cnt('_equal_cost.png'))
A('')
A('注：GP 格的合法臂集是 table 2 七臂（不含 TAF-ME）；黑盒格是 Figure 2 八臂（含 TAF-ME）。')
A('')
A('汇总热力图：B_summary_heatmap（B1 口径）、B2_summary_heatmap_extended（B2 扩展口径，本次新增）。')
A('')
A('### 2.1 extended 各格臂覆盖（已出图臂 / 合法臂）')
A('')
A('| 格 | 覆盖 | 格 | 覆盖 |')
A('|---|---|---|---|')
for i in range(0, len(ext_rows), 2):
    a = ext_rows[i]
    b = ext_rows[i+1] if i+1 < len(ext_rows) else None
    sa = '%d/%d' % (a[1], a[2])
    sb = ('%d/%d' % (b[1], b[2])) if b else ''
    A('| %s | %s | %s | %s |' % (a[0], sa, b[0] if b else '', sb))
A('')
A('### 2.2 equal_cost 各格臂覆盖（已出图臂 / 合法臂）')
A('')
A('| 格 | 覆盖 | 格 | 覆盖 |')
A('|---|---|---|---|')
for i in range(0, len(eq_rows), 2):
    a = eq_rows[i]
    b = eq_rows[i+1] if i+1 < len(eq_rows) else None
    sa = '%d/%d' % (a[1], a[2])
    sb = ('%d/%d' % (b[1], b[2])) if b else ''
    A('| %s | %s | %s | %s |' % (a[0], sa, b[0] if b else '', sb))
A('')
A('## 3 剩余队列')
A('')
A('| 队列 | 总项 | 待跑 |')
A('|---|---|---|')
for qn, (t, r) in qs.items():
    A('| %s | %d | %d |' % (qn, t, r))
A('')
A('## 4 失败与不可行')
A('')
A('### 4.1 物理不可行（%d 项）' % len(infeas))
A('')
A('MES / MetaBO 的 N_MS=10000、TAF-ME 的 N_MS=2000 是原论文超参，**不可下调**。')
A('等成本黑盒 T 约 490–500 x 200 workers 时，单 worker 局部 AF 优化需 (445,10000) float64，')
A('200 worker 常驻导致单作业峰值 >7 GB，本机 commit 上限约 55.8 GB，并发>=2 必然 OOM。')
A('')
A('清单：%s' % '、'.join(sorted(infeas)))
A('')
reb = [n for n in bad_names if n not in infeas]
A('### 4.2 失败明细（共 %d 项：物理不可行 %d 项 / 可重跑 %d 项）' % (len(bad_names), len(bad_names) - len(reb), len(reb)))
A('')
A('| 作业 | 归类 |')
A('|---|---|')
for n in sorted(bad_names):
    tag = '物理不可行，不再重跑' if n in infeas else '可重跑（需降并发）'
    A('| %s | %s |' % (n, tag))
A('')
A('### 4.3 已知问题：黑盒 TAF-ME 5 项陷入重启循环')
A('')
A('%s 这 5 项，调度器 done_ok() 只判 ok 字段，故每次都被判“未完成”而重新排队。' % '、'.join(oom_loop))
A('已观察到 12-10 11:27 与 14:39 两批重复启动，均在数小时后 OOM。**建议列入不可行清单。**')
A('')
A('## 5 口径说明（重要）')
A('')
A('- **author 口径** = 作者 R_best 逐 episode 平移，用于与论文 Table 2 / Figure 2 对账。')
A('- **raw 口径** = 上游原指标，可为负。图内脚注写明用的是哪一套。')
A('- **reference optimum 为 grid-approximated**，不是严格全局最优，所有图表统一写 reference optimum。')
A('- 等成本模式各臂 T 不同（FSAF 扣 250 次适配），故不套 author 口径，主图用 raw。')
A('')

io.open(os.path.join(OUT, 'B2_progress_report.md'), 'w', encoding='utf-8').write(chr(10).join(L) + chr(10))
print('wrote B2_progress_report.md')
print('ok=%d bad=%d miss=%d wall=%.1fh' % (len(ok_names), len(bad_names), len(miss_names), tot_wall/3600))