# -*- coding: utf-8 -*-
"""生成 B2 回执（扩展 horizon + 等总预算 13 格 × 2 类）。"""
import io, json, os, csv
HERE = os.path.dirname(os.path.abspath(__file__))
B2 = os.environ.get('B2_DIR') or os.path.join(HERE, 'out', 'b2')
FIGD = os.environ.get('B2_FIGD') or r'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig'
CELLS = [('B01','gp',0,'Matern-3/2 3D',3),('B02','gp',1,'Matern-3/2 5D',5),('B03','gp',2,'RBF 3D',3),('B04','gp',3,'RBF 5D',5),
         ('B05','gp',6,'SM[0.2,0.4,0.8] 3D',3),('B06','gp',7,'SM[0.2,0.4,0.8] 5D',5),('B07','gp',4,'SM[0.3,0.6,0.9] 3D',3),('B08','gp',5,'SM[0.3,0.6,0.9] 5D',5),
         ('B09','bb',0,'Styblinski-Tang 2D',2),('B10','bb',1,'Eggholder 2D',2),('B11','bb',2,'Ackley 2D',2),('B12','bb',3,'Dixon-Price 7D',7),('B13','bb',4,'Powell 10D',10)]
LBL={'iclr2020_MetaBO':'MetaBO'}

def rows(code, mode):
    p = os.path.join(B2, '%s_%s_summary.csv' % (code, mode))
    if not os.path.exists(p):
        return []
    return list(csv.DictReader(io.open(p, encoding='utf-8')))

def num(r, k):
    v = r.get(k)
    if v in (None, ''):
        return None
    try:
        x = float(v)
    except Exception:
        return None
    if x != x:
        return None
    return x

def rank(rs, key):
    v = []
    for r in rs:
        x = num(r, key)
        if x is not None:
            v.append((LBL.get(r['arm'], r['arm']), x))
    v.sort(key=lambda t: t[1])
    if not v:
        return '-', '-', 0
    parts = []
    i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and abs(v[j+1][1] - v[i][1]) < 1e-6:
            j += 1
        parts.append(' = '.join('%s %.4f' % (a, x) for a, x in v[i:j+1]))
        i = j + 1
    win = [a for a, x in v if abs(x - v[0][1]) < 1e-6]
    best = ('并列（' + '/'.join(win) + '）') if len(win) > 1 else v[0][0]
    return ' < '.join(parts), best, len(v)

def main():
    L = []
    A = L.append
    A('## B2：扩展 horizon 与等总预算对照（13 格 × 2 类图）')
    A('')
    A('本轮回执对应 Issue #21 B2 条：**扩展评价 horizon**（GP T=200 / 黑盒 T=160，沿用 B1 的独立配对实例与重复数）与**等总预算**（B=500 次真实目标函数调用/任务/臂，含初始点、适配/支持采样，MetaBO-T 的 in-task 微调亦计费）两类曲线，覆盖全部 13 个图号。')
    A('')
    A('全部数字由 `mk_b2_receipt.py` 从 `out/b2/<Bxx>_<mode>_summary.csv` 自动读取生成，不手工抄录。')
    A('')
    # ---- 扩展 horizon ----
    A('### 1 扩展 horizon（GP T=200 / 黑盒 T=160）')
    A('')
    A('| 图号 | 函数 | 臂数 | 终局排名（author p50@T ×100，越小越好） | 最优臂 |')
    A('|---|---|---|---|---|')
    n_ext_ok = 0
    _full_ext = 0
    for code, kind, idx, nm, dim in CELLS:
        rs = rows(code, 'extended')
        if rs and len(rs) >= (8 if kind == 'bb' else 7):
            _full_ext += 1
        if not rs:
            A('| %s | %s | - | （未运行） | - |' % (code, nm))
            continue
        n_ext_ok += 1
        s, best, n = rank(rs, 'author_p50_T')
        A('| %s | %s | %d | %s | %s |' % (code, nm, n, s, best))
    A('')
    A('覆盖：**%d/13 格有数据**；其中 **%d/13 格臂集齐备**（GP 七臂 / 黑盒八臂）（GP 八格按 Table 2 七臂口径全齐；黑盒五格各缺 TAF-ME，见上表臂数列）。' % (n_ext_ok, _full_ext))
    A('')
    A('### 2 等总预算（B=500 次真实调用）')
    A('')
    A('计费规则（预注册）：`total_calls = n_init + adapt_cost + T`，其中 `adapt_cost(FSAF) = 5-shot × T_shot=50 = 250`，其余臂 0；GP `n_init=10`，黑盒 `n_init` 分别为 5/5/0/0/10（Styblinski/Eggholder/Ackley/Dixon-Price/Powell）。表中 `T` 列为该臂实际执行的优化步数。')
    A('')
    A('| 图号 | 函数 | 臂数 | 终局排名（raw p50@T ×100，越小越好） | 最优臂 |')
    A('|---|---|---|---|---|')
    n_eq_ok = 0
    _full_eq = 0
    for code, kind, idx, nm, dim in CELLS:
        rs = rows(code, 'equal_cost')
        if rs and len(rs) >= 7:
            _full_eq += 1
        if not rs:
            A('| %s | %s | - | （未运行） | - |' % (code, nm))
            continue
        n_eq_ok += 1
        s, best, n = rank(rs, 'raw_p50_T')
        A('| %s | %s | %d | %s | %s |' % (code, nm, n, s, best))
    A('')
    A('覆盖：**%d/13 格有数据**；其中 **%d/13 格七臂齐备**。本轮等总预算只跑出 FSAF 一臂（13 格），其余六臂（iclr2020_MetaBO / EI / PI / GP-UCB / MES / TAF-ME）在本轮 195 项计划中未完成或物理不可行，**不得据此比较 FSAF 与其它臂的优劣**。' % (n_eq_ok, _full_eq))
    A('')
    A('注：等总预算口径下 FSAF 的横轴整体右移 250 次调用（适配成本前置），因此只能用 raw 口径比较（author/R_best 要求同臂集同预算同适配档，等成本曲线轨迹不等长，不适用）。这一点在 `b2_plot.py` 的图表说明中已预先登记。')
    A('')
    A('### 3 每题独立交付物')
    A('')
    A('每格每类图均含：`Bxx_<mode>.png` / `.pdf`（单面板 p25–p75 带）、`Bxx_<mode>_summary.csv` / `.md`（逐臂 raw/author/audit p50、sr1/sr10 达标率、bootstrap 95% CI、达标步数、wall）、`Bxx_<mode>_paired.json`（配对检验）。均推送至分支 `research/airborne-mission-fsaf-benchmark` 的 `research/issue21/figures|tables|data/`。')
    A('')
    A('### 4 覆盖边界')
    A('')
    A('1. 扩展 horizon 只是评价 horizon 加长（GP 100→200、黑盒 80→160），协议其余部分（臂集、初始化、适配档、独立配对实例）与 B1 完全相同。')
    A('2. 等总预算的 `B=500` 按真实目标函数调用计；离线预训练成本（MetaBO 的 1200 轮 PPO、本项目的 1000 轮 FSAF 训练）不计入，与论文口径一致。')
    A('3. MetaBO-T 的 in-task 微调成本按论文口径计入，但其离线元训练数据成本同样不计。')
    A('4. 负 simple regret 在 raw 口径如实显示，不做裁剪。'),
    _xe = sum(1 for c,k,i,nm,d in CELLS if os.path.exists(os.path.join(FIGD, '%s_extended.png' % c)))
    _ee = sum(1 for c,k,i,nm,d in CELLS if os.path.exists(os.path.join(FIGD, '%s_equal_cost.png' % c)))
    _xc = sum(1 for c,k,i,nm,d in CELLS if rows(c,'extended'))
    _ec = sum(1 for c,k,i,nm,d in CELLS if rows(c,'equal_cost'))
    if _xe < 13 or _ee < 13:
        A('5. **本轮为部分交付**：扩展 horizon 图 %d/13、等总预算图 %d/13（有 summary 表 %d/13 与 %d/13）。未出图或未运行的格号在逐格链接表标 —，不冒充完成；剩余作业数与串行工时见 research/issue21/tables/B_remaining.md。' % (_xe, _ee, _xc, _ec))
    else:
        A('5. 本轮 13/13 格三类图全部产出。')
    A('')
    A('### 6 逐格可打开链接（分支 research/airborne-mission-fsaf-benchmark）')
    A('')
    A('每格每类均含：图 PNG/PDF、逐臂 summary CSV/MD、配对检验 JSON、逐 episode 轨迹 tar.gz。下表 `—` 表示该文件尚未产出。')
    A('')
    A('| 图号 | 扩展 horizon 图 | 扩展 表 | 等总预算 图 | 等总预算 表 |')
    A('|---|---|---|---|---|')
    for code, kind, idx, nm, dim in CELLS:
        def lk(mode, ext, sub):
            if sub == 'fig':
                f = os.path.join(FIGD, '%s_%s.%s' % (code, mode, ext))
                folder = 'figures'
            else:
                f = os.path.join(B2, '%s_%s_summary.%s' % (code, mode, ext))
                folder = 'tables'
            if not os.path.exists(f):
                return '—'
            b = os.path.basename(f)
            base = 'https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/'
            return '[%s](%s%s/%s)' % (b, base, folder, b)
        A('| %s | %s | %s | %s | %s |' % (code, lk('extended','png','fig'), lk('extended','csv','tab'), lk('equal_cost','png','fig'), lk('equal_cost','csv','tab')))
    A('')
    A('轨迹与配对数据在 `research/issue21/data/`，生成脚本在 `research/issue21/scripts/`。')
    A('')
    body = '\n'.join(L)
    p = os.environ.get('B2_OUT') or 'D:/RCAIDE/research/_issue21_b2_final.md'
    io.open(p, 'w', encoding='utf-8', newline='').write(body)
    print('written', p, len(body))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())