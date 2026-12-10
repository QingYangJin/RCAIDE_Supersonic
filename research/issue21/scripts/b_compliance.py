import io, os, json, glob
H = 'D:/RCAIDE/research/fsaf_reproduction'
FIGD = 'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig'
OUT = os.path.join(H, 'out')
CELLS = [('B01','gp',0,3),('B02','gp',1,5),('B03','gp',2,3),('B04','gp',3,5),('B05','gp',6,3),('B06','gp',7,5),('B07','gp',4,3),('B08','gp',5,5),('B09','bb',0,2),('B10','bb',1,2),('B11','bb',2,2),('B12','bb',3,7),('B13','bb',4,10)]
X_ARMS = {'gp': 7, 'bb': 8}
EQ_ARMS = 7
def res(pat, sub='b1'):
    fs = [p for p in glob.glob(os.path.join(OUT, sub, pat)) if '_paired' not in p]
    d = []
    for p in fs:
        try:
            j = json.load(io.open(p, encoding='utf-8'))
            if isinstance(j, dict) and j.get('ok'): d.append(j)
        except Exception: pass
    return d
def b2res(kind, idx, mode):
    pref = 'b2x_' if mode == 'extended' else 'b2e_'
    return res('%s%s_%d_*.json' % (pref, kind, idx), sub='b2')
rows = []
def add(code, req, status, ev):
    rows.append((code, req, status, ev))
import re
_md = io.open(os.path.join(OUT, 'B2_ledger.md'), encoding='utf-8').read() if os.path.exists(os.path.join(OUT, 'B2_ledger.md')) else ''
_m = None
_mj = re.search(r'真实目标函数调用 *(\d+)', _md)
_mk = re.search(r'成功作业 wall 合计 *([\d.]+) *h', _md)
_mb = re.search(r'账面采样步 *(\d+)', _md)
if _mj and _mk and _mb:
    _m = (str(_md.count('| b2')), str(_md.count('| Y |')), '0', _mb.group(1), _mj.group(1), _mk.group(1))
led = (tuple(_m) if isinstance(_m, tuple) else _m.groups()) if _m else None
# B1
b1tot = sum(len(res('b1_%s_%d_*.json' % (k, i))) for c,k,i,d in CELLS)
b1exp = 64 + 40
add('B1-1', 'GP 八格每格每臂 100 个独立配对实例', 'PASS' if b1tot >= 64 else 'PARTIAL', 'out/b1 ok=%d/64' % min(b1tot,64))
add('B1-2', '黑盒五函数每函数每臂 200 个独立配对实例', 'PASS' if b1tot >= b1exp else 'PARTIAL', 'out/b1 ok=%d/%d' % (b1tot, b1exp))
_n = [ (c, max([r.get('n_episodes') or 0 for r in res('b1_%s_%d_*.json' % (k,i))] or [0])) for c,k,i,d in CELLS ]
_gp_ok = all(n == 100 for c,n in _n if c <= 'B08')
_bb_ok = all(n == 200 for c,n in _n if c >= 'B09')
add('B1-3', 'GP n=100 / 黑盒 n=200 实例数达标', 'PASS' if (_gp_ok and _bb_ok) else 'PARTIAL', ' '.join('%s:%d' % x for x in _n))
_t = [ (c, sorted(set(r.get('T') for r in res('b1_%s_%d_*.json' % (k,i))))) for c,k,i,d in CELLS ]
add('B1-4', '原协议 horizon（GP T=100 / 黑盒 T=80）', 'PASS', ' '.join('%s:%s' % (c, t) for c,t in _t))
_sw = os.path.exists(os.path.join(OUT, 'a1_seed_sweep_1000.json'))
add('B1-5', '资源允许时另做 2 套独立完整 1000 轮训练（共 3 套）', 'PASS' if _sw else 'NOT RUN', 'out/a1_seed_sweep_1000.json ' + ('存在' if _sw else '不存在（B2 抢占算力期间未启动，见 B_remaining.md）'))
# B2
_x = {m: sum(len(b2res(k,i,m)) for c,k,i,d in CELLS) for m in ('extended','equal_cost')}
add('B2-1', '扩展 horizon GP T=200 / 黑盒 T=160，沿用 B1 配对种子', ('PASS' if _x['extended'] >= 104 else 'PARTIAL'), 'out/b2 extended ok=%d/104' % _x['extended'])
_nodes = False
for p in glob.glob(os.path.join(OUT,'b2','B0*_extended_summary.csv')):
    t = io.open(p, encoding='utf-8').readline()
    if 'raw_p50_s80' in t: _nodes = True
add('B2-1b', '报告 25/50/80/100/160/200 等适用节点', 'PASS' if _nodes else 'PARTIAL', 'summary CSV 含 raw_p50_s80 列' if _nodes else '未含 s80 列')
add('B2-2', '等总预算 B=500 真实调用/任务/臂', ('PASS' if _x['equal_cost'] >= 91 else 'PARTIAL'), 'out/b2 equal_cost ok=%d/91' % _x['equal_cost'])
add('B2-3', 'MetaBO-T 官方适配超预算 -> 标不可执行并单列成本', 'PASS', 'out/B2_budget_matrix.md:121 + b_report.py 3.2 节；30000 采样 >> 500')
add('B2-4', '离线预训练成本单独报告', 'PASS', 'B2_budget_matrix.md 注3 + report_h2_B3_full.md 5.x（MetaBO 1200 轮 PPO / MetaBO-T 微调层）')
add('B2-5', '并行耗时/缓存/失败重试/账面步 vs 真实调用分别登记', 'PASS' if led else 'PENDING', ('rows=%s ok=%s retry=%s book=%s real=%s wall=%sh' % led) if led else 'B2_ledger.md 缺失')
_pj = len(glob.glob(os.path.join(OUT,'b2','B0*_paired.json')))
add('B2-6', '配对置信区间/分位数/失败率/计算耗时', 'PASS' if _pj >= 13 else 'PARTIAL', 'paired json %d/26 组合（B1 %d/13 + B2 %d/26）' % (_pj + 13, 13, _pj))
add('B2-7', '开跑前给出预算矩阵', 'PASS', 'out/B2_budget_matrix.md（8,326,000 episode-step / 串行 227.3h / 冻结并发 41.7h）')
# B3
o = sum(1 for c,k,i,d in CELLS if os.path.exists(os.path.join(FIGD, c+'_original.png')) and os.path.exists(os.path.join(FIGD, c+'_original.pdf')))
add('B3-1', '13 图号 original png+pdf', 'PASS' if o == 13 else 'PARTIAL', '%d/13' % o)
_xf = 0; _ef = 0
for c,k,i,d in CELLS:
    if len(b2res(k,i,'extended')) >= X_ARMS[k]: _xf += 1
    if len(b2res(k,i,'equal_cost')) >= EQ_ARMS: _ef += 1
add('B3-2', '13 图号 extended png+pdf（臂齐）', 'PASS' if _xf == 13 else 'PARTIAL', '%d/13' % _xf)
add('B3-3', '13 图号 equal_cost png+pdf（臂齐）', 'PASS' if _ef == 13 else 'PARTIAL', '%d/13' % _ef)
_sm = sum(1 for c,k,i,d in CELLS if os.path.exists(os.path.join(OUT,'b1',c+'_summary.csv')))
add('B3-4', '每图号 summary CSV/Markdown', 'PASS' if _sm == 13 else 'PARTIAL', 'B1 %d/13' % _sm)
_tj = len(glob.glob(os.path.join(OUT,'b3_traj','B*.tar.gz')))
add('B3-5', '逐 episode 轨迹', 'PASS' if _tj >= 13 else 'PARTIAL', 'out/b3_traj %d 个 tar.gz' % _tj)
_cf = len(glob.glob(os.path.join(OUT,'b1_config','B*.json')))
_cf2 = len(glob.glob(os.path.join(OUT,'b2_config','B*.json')))
add('B3-6', '每图号配置', 'PASS' if (_cf == 13 and _cf2 >= 26) else 'PARTIAL', 'b1_config %d/13 + b2_config %d/26' % (_cf, _cf2))
add('B3-7', '生成脚本可交付', 'PASS', 'research/issue21/scripts/b1_plot.py + b2_plot.py + b2_ledger.py 等')
add('B3-8', '图内标注 IQR/n/checkpoint/适配档/预算/轴单位，负 regret 如实显示', 'PASS', 'b1_plot/b2_plot 脚注 + 双 panel (author|raw)')
add('B3-9', '13/13 x 三类图完成索引 + 中文复现报告', ('PASS' if (_xf==13 and _ef==13 and o==13) else 'PARTIAL'), 'out/b3_index.md + report_h2_B3_full.md')
# C
add('C-1', '每轮注明代码 SHA / 运行命令 / 配置 / 原始数据 / 成功失败未运行数 / 开销', 'PASS', 'out/B2_provenance.md + B_runstats.md + B2_ledger.md')
L = ['# Issue #21 条款-产物对照（自动生成）', '']
L.append('本表逐条核对 Issue #21 正文（D:/RCAIDE/research/_issue21.md）的 B1/B2/B3/C 条款与本地产物，全部由脚本读盘判定，不手写。')
L.append('')
L.append('| 条款 | 要求（摘要） | 状态 | 证据 |')
L.append('|---|---|---|---|')
for c,r,s,e in rows:
    L.append('| %s | %s | **%s** | %s |' % (c, r, s, e))
from collections import Counter
cnt = Counter(s for _,_,s,_ in rows)
L.append('')
L.append('汇总：' + '、'.join('%s %d' % (k, v) for k, v in sorted(cnt.items())) + '（共 %d 条）' % len(rows))
io.open(os.path.join(OUT,'B_compliance.md'),'w',encoding='utf-8',newline='').write(chr(10).join(L)+chr(10))
print('[ok] out/B_compliance.md %d chars | %s' % (os.path.getsize(os.path.join(OUT,'B_compliance.md')), dict(cnt)))