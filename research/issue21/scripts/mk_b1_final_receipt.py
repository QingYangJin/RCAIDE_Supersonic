# -*- coding: utf-8 -*-
import os, io, csv, json
HERE = os.path.dirname(os.path.abspath(__file__))
B1 = os.path.join(HERE, 'out', 'b1')
CELLS = [('B01','gp',0,'Matern-3/2 3D',25),('B02','gp',1,'Matern-3/2 5D',50),('B03','gp',2,'RBF 3D',25),('B04','gp',3,'RBF 5D',50),
         ('B05','gp',6,'SM[0.2,0.4,0.8] 3D',25),('B06','gp',7,'SM[0.2,0.4,0.8] 5D',50),('B07','gp',4,'SM[0.3,0.6,0.9] 3D',25),('B08','gp',5,'SM[0.3,0.6,0.9] 5D',50),
         ('B09','bb',0,'Styblinski-Tang 2D',50),('B10','bb',1,'Eggholder 2D',50),('B11','bb',2,'Ackley 2D',50),('B12','bb',3,'Dixon-Price 7D',50),('B13','bb',4,'Powell 10D',50)]
LBL={'iclr2020_MetaBO':'MetaBO'}
def rows(code):
    p=os.path.join(B1,'%s_summary.csv'%code)
    if not os.path.exists(p): return []
    return list(csv.DictReader(io.open(p,encoding='utf-8')))
out=[]
out.append('## B1 原论文预算复现：13/13 格全部完成（104/104 作业）')
out.append('')
out.append('本轮为 **B1 收官轮**：`out/_b1jobs_gp.json`(64) + `out/_b1jobs_bb.json`(40) 共 104 个作业全部 ok=True，无跳过、无失败。GP 每格每臂 100 个独立配对实例（`--n-episodes 100 --n-workers 100`），黑盒每格每臂 200 个（`--n-episodes 200 --n-workers 200`）。')
out.append('')
out.append('### 1 全 13 格终局排名（author 口径 p50@T ×100，越小越好）')
out.append('')
out.append('| 图号 | 函数 | 臂数 | 终局排名（arm: 值） | 最优臂 |')
out.append('|---|---|---|---|---|')
for code,kind,idx,nm,node in CELLS:
    rs=rows(code)
    v=[]
    for r in rs:
        try: x=float(r['author_p50_x100'])
        except Exception: continue
        v.append((LBL.get(r['arm'],r['arm']), x))
    v.sort(key=lambda t:t[1])
    # 并列处理：值差 < 1e-6 视为并列，用 = 连接
    parts=[]; i=0
    while i < len(v):
        j=i
        while j+1 < len(v) and abs(v[j+1][1]-v[i][1]) < 1e-6: j+=1
        grp=' = '.join('%s %.4f'%(a,x) for a,x in v[i:j+1])
        parts.append(grp)
        i=j+1
    s=' < '.join(parts)
    win=[a for a,x in v if abs(x-v[0][1]) < 1e-6] if v else []
    best=('并列（'+'/'.join(win)+'）') if len(win)>1 else (v[0][0] if v else '-')
    out.append('| %s | %s | %d | %s | %s |'%(code,nm,len(v),s,best))
out.append('')
out.append('### 2 论文 Table 2 对账（B01–B08 八格，论文只覆盖 GP 合成函数）')
out.append('')
cmp=json.load(io.open(os.path.join(HERE,'out','b1_paper_cmp.json'),encoding='utf-8'))
a=cmp['agree']
out.append('| 指标 | 值 |')
out.append('|---|---|')
out.append('| 覆盖格数 | %d/8 |'%len(cmp['detail']))
out.append('| 两节点 Spearman 均值 | %.4f（n=%d） |'%(cmp['rho_mean'],2*len(cmp['detail'])))
out.append('| 最优臂一致（首节点） | %d/%d |'%(a[0],a[1]))
out.append('| 最优臂一致（第二节点） | %d/%d |'%(a[2],a[3]))
out.append('')
out.append('逐格 rho（首/次节点）：'+'；'.join('%s %.3f/%.3f'%(d['code'],d['rho'][0],d['rho'][1]) for d in cmp['detail']))
out.append('')
out.append('### 3 每图独立交付物')
out.append('')
out.append('13 格每格均含：`Bxx_original.png`/`.pdf`（(a) author/R_best 口径 + (b) raw 口径双面板，25–75% IQR 带，标题标注 T 与 n）、`Bxx_summary.md`/`.csv`（逐臂 raw/author/audit p50、sr1/sr10、CI、wall）、`Bxx_paired.json`（Wilcoxon 配对检验）、`b3_traj/Bxx.tar.gz`（逐 episode 轨迹）。全部经 `_push_issue21.py` 推送到分支 `research/airborne-mission-fsaf-benchmark` 的 `research/issue21/`。')
out.append('')
out.append('索引：`research/issue21/tables/B_delivery_index.md`；中文报告：`research/issue21/B_reports/report_h2_B3_full.md`。')
out.append('')
out.append('### 4 覆盖边界（不隐藏）')
out.append('')
out.append('1. FSAF 权重为本项目自训 1000 轮（run `2026-12-05-15-09-43`），非作者权重（上游未发布 FSAF 权重）；评测口径为论文冻结的 5-shot 适配（li=5 → theta_4）。')
out.append('2. MetaBO 用的是仓库自带 `iclr2020_weight/*_1200` 预训练权重，其 1200 轮 PPO 成本未计入；TAF-ME 源模型同为仓库自带 pkl。')
out.append('3. 负 simple regret 如实显示（raw 口径）：上游 `function_gym.get_reward` 的 y_max 在离散候选集取，连续域可更高。author 口径按作者 `plot_results.py:42-87` 的 R_best 规则在同 episode 全臂内平移，不改相对排名。')
out.append('4. 论文 Table 2 只覆盖 B01–B08；B09–B13 黑盒在论文中以 Figure 2 定性曲线呈现，不做数值对账。')
out.append('5. HPO 与 MetaBO-T 的 in-task 微调成本未复现（详见 B0 预注册与本报告第 5 节）。')
out.append('')
REC=[('Round 2（A0–A3 + B01–B04）','7487053265'),('Round 3 第一批（B01–B04、B07）','7488470648'),('第六批 B08','7489753550'),('第七批 B09','7490212444'),('B10','7490918427'),('B05','7491641444'),('B06','7493200042'),('B11','7493821559'),('B12/B13','7495966796')]
out.append('### 4.1 已发布的逐图回执（同一 issue #21）')
out.append('')
for nm,idx in REC:
    out.append('- [%s](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-%s)' % (nm, idx))
out.append('')
out.append('### 5 下一步')
out.append('')
out.append('B2（扩展 horizon GP T=200 / 黑盒 T=160 + 等总预算 B=500）已由 `b2_pipeline2.py` 单点驱动启动，四批共 195 个作业、约 8,326,000 episode-step，按冻结并发折算 ~41 h 墙钟；完成后出 13 格 × 2 类图并另行回执。')
body='\n'.join(out)
p='D:/RCAIDE/research/_issue21_b1_final.md'
io.open(p,'w',encoding='utf-8').write(body)
print('written',p,len(body))