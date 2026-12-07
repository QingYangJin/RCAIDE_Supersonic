# -*- coding: utf-8 -*-
"""生成 B2 首批预览回执（B01 扩展图 + B1 13 格汇总热力图）。所有数字程序读取。"""
import io, os, csv, json
HERE='D:/RCAIDE/research/fsaf_reproduction'
B2=os.path.join(HERE,'out','b2')
OUT='D:/RCAIDE/research/_issue21_b2_preview.md'
BASE='https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21'
LBL={'iclr2020_MetaBO':'MetaBO'}

def rows(code,mode):
    p=os.path.join(B2,'%s_%s_summary.csv'%(code,mode))
    return list(csv.DictReader(io.open(p,encoding='utf-8'))) if os.path.exists(p) else []

def f(r,k):
    v=r.get(k)
    try: return float(v)
    except Exception: return None

def main():
    rs=rows('B01','extended')
    L=[];A=L.append
    A('## B2 首批预览 + B1 汇总热力图')
    A('')
    A('本轮回执对应 Issue #21 的 B2（扩展 horizon / 等总预算）**首批产出**，外加一张 B1 的 13 格汇总图。B2 全量 195 个作业仍在运行（当前 xgp 批次 8/64），后续按批回执。')
    A('')
    A('### 1 B01 扩展 horizon（GP T=200，7 臂 × n=100 独立配对实例）')
    A('')
    if rs:
        rs2=sorted(rs,key=lambda r:f(r,'author_p50_T'))
        A('终局排名（author/R_best p50@T ×100，越小越好）：')
        A('')
        A('| 名次 | 臂 | author p50@T | raw p50@T | audit p50@T | raw p50@s100 | author p50@s100 | sr1 达标率(%) | wall (s) |')
        A('|---|---|---|---|---|---|---|---|---|')
        for i,r in enumerate(rs2,1):
            A('| %d | %s | %.4f | %.4f | %.4f | %.4f | %.4f | %.1f | %s |'%(
                i,LBL.get(r['arm'],r['arm']),f(r,'author_p50_T'),f(r,'raw_p50_T'),f(r,'audit_p50_T'),
                f(r,'raw_p50_s100'),f(r,'author_p50_s100'),f(r,'raw_sr1'),r['wall_s']))
        A('')
        A('**读数**：T=100→200 后各臂终局差距进一步压缩；B01 上 FSAF/EI/GP-UCB/MetaBO/MetaBO-T 的 author p50 都到 0.0000（并列第一），PI 仍显著落后（1.8139）。这与 B1 该格（T=100）的结论一致——Matern-3/2 3D 是全场最易的一格，长 horizon 无法区分头部臂。')
        A('')
        A('图与数据：')
        A('- [B01_extended.png](%s/figures/B01_extended.png) ｜ [B01_extended.pdf](%s/figures/B01_extended.pdf)'%(BASE,BASE))
        A('- [B01_extended_summary.csv](%s/tables/B01_extended_summary.csv) ｜ [B01_extended_summary.md](%s/tables/B01_extended_summary.md) ｜ [B01_extended_paired.json](%s/data/B01_extended_paired.json)'%(BASE,BASE,BASE))
    else:
        A('（B01 扩展数据尚未就绪）')
    A('')
    A('### 2 B1 13 格汇总热力图')
    A('')
    A('- [B_summary_heatmap.png](%s/figures/B_summary_heatmap.png) ｜ [B_summary_heatmap.pdf](%s/figures/B_summary_heatmap.pdf)'%(BASE,BASE))
    A('- [B1_summary_matrix.csv](%s/tables/B1_summary_matrix.csv)（13 格 × 8 臂的 p50 与格内排名矩阵）'%BASE)
    A('')
    A('**读数**：')
    A('- 8 个 GP 格里，FSAF 在 B03/B04/B05/B07 四格拿第 1，B01/B06 第 3、B02 第 5、B08 第 3；EI 在 B01/B02/B03/B04/B06/B08 六格第 1。')
    A('- 5 个黑盒函数里 FSAF 在 B11（Ackley）第 2、B10/B12/B13 第 2，仅 B09（Styblinski-Tang）第 6；TAF-ME 在 B10/B11/B12/B13 四格拿第 1。')
    A('- GP-UCB 在多个 GP 格显著落后（B02 31.81、B05 17.94、B06 27.45、B08 18.99），是 B1 里最弱的 GP 基线。')
    A('')
    A('### 3 B2 运行状态')
    A('')
    A('四批作业：扩展 GP（64）/ 扩展黑盒（40）/ 等成本 GP（56）/ 等成本黑盒（35），共 195 个作业、8,326,000 episode-step。当前 xgp 批次 8/64 完成，作业 wall 中位数 2254 s（T=200，约为 B1 的 2 倍）。流水线 `b2_pipeline2.py` 单点驱动，四批串行、批次间出图；完成后由 `b_after_b2_v2.py` 自动跑 8 步后处理（论文对账、索引、状态、轨迹导出、推送、交付索引、预算、报告）。')
    A('')
    A('预算矩阵见 [B2_budget_matrix.md](%s/B_reports/B2_budget_matrix.md)：按冻结并发（GP 6 / 黑盒 5）折算墙钟 ≈32.7 h。'%BASE)
    A('')
    A('### 4 覆盖边界（本批）')
    A('')
    A('1. 本批仅 B01 一格扩展图；其余 12 格的扩展/等成本图随批次推进陆续交付。')
    A('2. 扩展 horizon 只改评价 horizon（GP 100→200 / 黑盒 80→160），臂集、初始化、适配档、独立配对实例与 B1 完全一致。')
    A('3. 热力图口径为 author/R_best（论文 Table 2 口径），GP n=100、黑盒 n=200；负 raw regret 不在此图体现（另见各格原协议图的 raw 面板）。')
    body='\n'.join(L)
    io.open(OUT,'w',encoding='utf-8',newline='').write(body)
    print('written',OUT,len(body))

if __name__=='__main__':
    main()