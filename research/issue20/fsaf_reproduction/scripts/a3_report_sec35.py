# -*- coding: utf-8 -*-
"""生成 report_h2_A3.md 的 3.5 节（训练量敏感性），引用 out/a3_tab_trainbudget.md（幂等）。"""
import os, io
HERE = os.path.dirname(os.path.abspath(__file__))
RP = os.path.join(HERE, 'report_h2_A3.md')
TB = os.path.join(HERE, 'out', 'a3_tab_trainbudget.md')
H = '### 3.5 训练量敏感性：300 / 710 / 1000 三档对照'
if not os.path.exists(TB):
    print('skip: %s missing' % TB); raise SystemExit(0)
body = io.open(TB, encoding='utf-8').read().rstrip()
lines = body.splitlines()
# 去掉一级标题与空行开头，保留其余（口径说明、三张表、读数说明）
keep = []
for l in lines:
    if l.startswith('# '):
        continue
    if l.startswith('## '):
        l = '#### ' + l[3:]
    keep.append(l)
while keep and not keep[0].strip():
    keep.pop(0)
core = '\n'.join(keep)
intro = ('本节回答 A1 报告 3.4 提出的问题：「上一轮 59 轮时 FSAF 在 GP Table 2 八格 0/8 夺冠，'
         '是不是单纯训练量不足？」三档之间**只改训练量**，评测协议、臂集、episode 数、'
         '种子全部相同，因此差值可直接归因到训练量。'
         '完整表由 `a3_trainbudget.py` 生成（源文件 `out/a3_tab_trainbudget.md`），下面是现场快照。')
sec = H + '\n\n' + intro + '\n\n' + core + '\n\n'
txt = io.open(RP, encoding='utf-8', newline='').read()
crlf = '\r\n' in txt
if crlf:
    sec = sec.replace('\n', '\r\n')
    H2 = H.replace('\n', '\r\n')
else:
    H2 = H
if H2 in txt:
    i = txt.index(H2)
    # 到下一个 '## ' 之前的 '### ' 或 '## '
    j = len(txt)
    for mark in ('\r\n## 4 GP 合成函数' if crlf else '\n## 4 GP 合成函数', '\r\n### 4.' if crlf else '\n### 4.'):
        k = txt.find(mark, i + len(H2))
        if k != -1 and k < j:
            j = k + (2 if crlf else 1)
    txt = txt[:i] + sec + txt[j:]
    print('replaced 3.5')
else:
    anchor = '## 4 GP 合成函数：Figure 2 复刻'
    if crlf: anchor = anchor
    k = txt.index(anchor)
    txt = txt[:k] + sec + txt[k:]
    print('inserted 3.5')
io.open(RP, 'w', encoding='utf-8', newline='').write(txt)
print('report_h2_A3.md chars=%d' % len(txt))