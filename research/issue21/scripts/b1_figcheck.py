# -*- coding: utf-8 -*-
"""B1 逐图交付自检：13 格 x 原协议五件套 + 配置 + 轨迹。

Issue #21 B3 要求每图号至少交付：Bxx_original.png/pdf、summary.csv/md、逐 episode 轨迹、配置、生成脚本。
输出 out/B1_figcheck.md + .json。
"""
import io, os, json, csv, struct, glob

H = os.path.dirname(os.path.abspath(__file__))
FIG = r'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig'
B1 = os.path.join(H, 'out', 'b1')
TRAJ = os.path.join(H, 'out', 'b3_traj')
CFG = os.path.join(H, 'out', 'b1_config')
OUT = os.path.join(H, 'out')
NAME = [('B01','Matern-3/2 3D','gp',0,7),('B02','Matern-3/2 5D','gp',1,7),('B03','RBF 3D','gp',2,7),
        ('B04','RBF 5D','gp',3,7),('B05','SM[0.2,0.4,0.8] 3D','gp',6,7),('B06','SM[0.2,0.4,0.8] 5D','gp',7,7),
        ('B07','SM[0.3,0.6,0.9] 3D','gp',4,7),('B08','SM[0.3,0.6,0.9] 5D','gp',5,7),
        ('B09','Styblinski-Tang 2D','bb',0,8),('B10','Eggholder 2D','bb',1,8),('B11','Ackley 2D','bb',2,8),
        ('B12','Dixon-Price 7D','bb',3,8),('B13','Powell 10D','bb',4,8)]
NEED_COLS = ['arm','n','T','raw_p50_x100','author_p50_x100','audit_p50_x100','wall_s','n_workers','n_episodes']

def png_size(p):
    try:
        d = io.open(p, 'rb').read(33)
        if d[:8] != b'\x89PNG\r\n\x1a\n':
            return None
        return struct.unpack('>II', d[16:24])
    except Exception:
        return None

def main():
    rows = []
    for code, nm, kind, idx, need in NAME:
        d = {'cell': code, 'name': nm, 'kind': kind}
        png = os.path.join(FIG, '%s_original.png' % code)
        pdf = os.path.join(FIG, '%s_original.pdf' % code)
        csvp = os.path.join(B1, '%s_summary.csv' % code)
        mdp = os.path.join(B1, '%s_summary.md' % code)
        prd = os.path.join(B1, '%s_paired.json' % code)
        tz = os.path.join(TRAJ, '%s.tar.gz' % code)
        cfgp = os.path.join(CFG, '%s.json' % code)
        d['png'] = os.path.exists(png)
        d['png_bytes'] = os.path.getsize(png) if d['png'] else 0
        d['png_size'] = png_size(png)
        d['pdf'] = os.path.exists(pdf)
        d['pdf_bytes'] = os.path.getsize(pdf) if d['pdf'] else 0
        d['csv'] = os.path.exists(csvp)
        d['md'] = os.path.exists(mdp)
        d['paired'] = os.path.exists(prd)
        d['traj'] = os.path.exists(tz)
        d['traj_bytes'] = os.path.getsize(tz) if d['traj'] else 0
        d['config'] = os.path.exists(cfgp)
        n_arm = 0
        miss = []
        if d['csv']:
            rr = list(csv.DictReader(io.open(csvp, encoding='utf-8')))
            n_arm = len(rr)
            if rr:
                hdr = list(rr[0].keys())
                miss = [c for c in NEED_COLS if c not in hdr]
        d['n_arm'] = n_arm
        d['need'] = need
        d['miss_cols'] = miss
        d['full'] = all([d['png'], d['pdf'], d['csv'], d['md'], d['paired'], d['traj'], d['config']]) and n_arm >= need and not miss
        rows.append(d)
    L = []
    L.append('# B1 逐图交付自检（13 格 x 原协议）')
    L.append('')
    L.append('要求（Issue #21 B3）：每图号 `Bxx_original.png/pdf` + `summary.csv/md` + 逐 episode 轨迹 + 配置 + 生成脚本。')
    L.append('')
    L.append('| 图号 | 函数 | 族 | 臂数(需求) | png | pdf | csv | md | paired | traj | config | 五件套+ | 缺列 |')
    L.append('|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    def m(x):
        return 'OK' if x else '—'
    for d in rows:
        L.append('| %s | %s | %s | %d(%d) | %s | %s | %s | %s | %s | %s | %s | %s | %s |' % (
            d['cell'], d['name'], 'GP' if d['kind'] == 'gp' else 'BB', d['n_arm'], d['need'],
            m(d['png']), m(d['pdf']), m(d['csv']), m(d['md']), m(d['paired']), m(d['traj']), m(d['config']),
            'OK' if d['full'] else 'PARTIAL', ','.join(d['miss_cols']) if d['miss_cols'] else '-'))
    L.append('')
    L.append('汇总：png %d/13, pdf %d/13, traj %d/13, config %d/13, 完整 %d/13' % (
        sum(1 for d in rows if d['png']), sum(1 for d in rows if d['pdf']),
        sum(1 for d in rows if d['traj']), sum(1 for d in rows if d['config']),
        sum(1 for d in rows if d['full'])))
    txt = chr(10).join(L)
    io.open(os.path.join(OUT, 'B1_figcheck.md'), 'w', encoding='utf-8').write(txt)
    io.open(os.path.join(OUT, 'B1_figcheck.json'), 'w', encoding='utf-8').write(json.dumps(rows, indent=1, ensure_ascii=False))
    print(txt)

if __name__ == '__main__':
    main()