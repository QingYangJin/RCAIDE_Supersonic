# -*- coding: utf-8 -*-
"""解析论文 Table 2 全部 8 格全部百分位 -> out/paper_table2.json
列序（论文表头）：SM[0.2,0.4,0.8] / SM[0.3,0.6,0.9] / RBF / Matern-3/2
每格两个数 = (step_a, step_b)：3D 为 (25,50)，5D 为 (50,100)
"""
import os, re, json, io
P = 'D:/RCAIDE/research/fsaf_reproduction'
txt = io.open(os.path.join(P, 'paper/fsaf_text.txt'), encoding='utf-8', errors='replace').read().splitlines()
s3 = s5 = None
for i, l in enumerate(txt):
    s = l.strip()
    if s.startswith('AF P SM periods=') and 'RBF 3D' in l: s3 = i
    if s.startswith('AF P SM periods=') and 'RBF 5D' in l: s5 = i
NAMES = ['SM0204', 'SM0306', 'RBF', 'Matern32']
AFS = ['FSAF', 'MetaBO', 'MetaBO-T', 'EI', 'PI', 'GP-UCB', 'MES']


def parse_block(start):
    data = {}; cur = None; i = start + 1
    while i < len(txt) and i < start + 46:
        l = txt[i].strip()
        if l.startswith('====='): break
        if l.startswith('AF P SM periods='): break
        m = re.match(r'^(FSAF|MetaBO-T|MetaBO|EI|PI|GP-UCB|MES)\s+(25|50|75|90)%\s+(.*)$', l)
        if m:
            cur = m.group(1); q = int(m.group(2)); rest = m.group(3)
        else:
            m2 = re.match(r'^(25|50|75|90)%\s+(.*)$', l)
            if m2 and cur:
                q = int(m2.group(1)); rest = m2.group(2)
            else:
                i += 1; continue
        nums = [float(x) for x in re.findall(r'-?\d+\.\d+', rest)]
        if len(nums) < 8:
            i += 1; continue
        for j, nm in enumerate(NAMES):
            data[(cur, nm, q)] = (nums[2*j], nums[2*j+1])
        i += 1
    return data


D3 = parse_block(s3); D5 = parse_block(s5)
CELL = {'B01': ('Matern32', D3, 3), 'B02': ('Matern32', D5, 5), 'B03': ('RBF', D3, 3), 'B04': ('RBF', D5, 5),
        'B05': ('SM0204', D3, 3), 'B06': ('SM0204', D5, 5), 'B07': ('SM0306', D3, 3), 'B08': ('SM0306', D5, 5)}
res = {}
for code, (nm, D, dim) in CELL.items():
    r = {}
    for af in AFS:
        r[af] = {}
        for q in (25, 50, 75, 90):
            v = D.get((af, nm, q))
            r[af][q] = list(v) if v else None
    res[code] = r
io.open(os.path.join(P, 'out/paper_table2.json'), 'w', encoding='utf-8').write(
    json.dumps(res, indent=1, ensure_ascii=False))
print('wrote out/paper_table2.json')
for code in ['B01','B02','B03','B04','B05','B06','B07','B08']:
    print(code, ' '.join('%s=%.2f/%.2f' % (af, res[code][af][50][0], res[code][af][50][1]) for af in AFS))