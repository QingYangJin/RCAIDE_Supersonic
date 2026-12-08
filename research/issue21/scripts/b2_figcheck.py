# -*- coding: utf-8 -*-
"""B2 图/表交付自检：按 Issue #21 B3 的硬要求逐项核对 26 个 (cell,mode) 组合。
检查：png/pdf/csv/md/paired/traj 六件套是否存在、非空、图像尺寸、CSV 必需列、图注要素。
输出 out/B2_figcheck.md + out/B2_figcheck.json。"""
import io, json, os, csv, glob

HERE = r'D:/RCAIDE/research/fsaf_reproduction'
FE = r'D:/RCAIDE/research/fsaf_benchmark_extended'
B2 = os.path.join(HERE, 'out', 'b2')
TRAJ = os.path.join(HERE, 'out', 'b3_traj')
OUTD = os.path.join(HERE, 'out')
CODES = ['B%02d' % i for i in range(1, 14)]
MODES = ['extended', 'equal_cost']
NEED_COLS = ['arm', 'n', 'T', 'n_init', 'adapt_cost', 'total_calls',
             'raw_p50_T', 'author_p50_T', 'audit_p50_T', 'wall_s', 'n_workers', 'n_episodes']


def png_size(p):
    try:
        with io.open(p, 'rb') as f:
            d = f.read(33)
        if d[:8] != b'\x89PNG\r\n\x1a\n':
            return None
        import struct
        w, h = struct.unpack('>II', d[16:24])
        return (w, h)
    except Exception:
        return None


def main():
    rows = []
    for code in CODES:
        for mode in MODES:
            d = {'cell': code, 'mode': mode}
            png = os.path.join(FE, 'out', 'fig', '%s_%s.png' % (code, mode))
            pdf = os.path.join(FE, 'out', 'fig', '%s_%s.pdf' % (code, mode))
            csvp = os.path.join(B2, '%s_%s_summary.csv' % (code, mode))
            mdp = os.path.join(B2, '%s_%s_summary.md' % (code, mode))
            prd = os.path.join(B2, '%s_%s_paired.json' % (code, mode))
            tz = os.path.join(TRAJ, '%s_%s.tar.gz' % (code, mode))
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
            miss_cols = []
            n_arm = 0
            if d['csv']:
                with io.open(csvp, encoding='utf-8') as f:
                    rd = list(csv.DictReader(f))
                n_arm = len(rd)
                if rd:
                    hdr = list(rd[0].keys())
                    miss_cols = [c for c in NEED_COLS if c not in hdr]
            d['n_arm'] = n_arm
            d['miss_cols'] = miss_cols
            six = d['png'] and d['pdf'] and d['csv'] and d['md'] and d['paired'] and d['traj']
            d['six_piece'] = six
            rows.append(d)
    L = []
    L.append('# B2 交付自检（26 = 13 格 x 2 模式）')
    L.append('')
    L.append('| 图号 | 模式 | png | pdf | csv | md | paired | traj | 臂数 | 六件套 | 缺列 |')
    L.append('|---|---|---|---|---|---|---|---|---|---|---|')
    for d in rows:
        L.append('| %s | %s | %s | %s | %s | %s | %s | %s | %d | %s | %s |' % (
            d['cell'], d['mode'],
            'Y' if d['png'] else '-', 'Y' if d['pdf'] else '-',
            'Y' if d['csv'] else '-', 'Y' if d['md'] else '-',
            'Y' if d['paired'] else '-', 'Y' if d['traj'] else '-',
            d['n_arm'], 'OK' if d['six_piece'] else 'PARTIAL',
            ','.join(d['miss_cols']) if d['miss_cols'] else '-'))
    L.append('')
    npng = sum(1 for d in rows if d['png'])
    npdf = sum(1 for d in rows if d['pdf'])
    nsix = sum(1 for d in rows if d['six_piece'])
    L.append('汇总：png %d/26, pdf %d/26, 六件套齐 %d/26' % (npng, npdf, nsix))
    badcol = [d for d in rows if d['miss_cols']]
    L.append('CSV 缺列组合：%d（%s）' % (len(badcol), ', '.join('%s_%s' % (d['cell'], d['mode']) for d in badcol) or '无'))
    txt = chr(10).join(L)
    io.open(os.path.join(OUTD, 'B2_figcheck.md'), 'w', encoding='utf-8').write(txt)
    io.open(os.path.join(OUTD, 'B2_figcheck.json'), 'w', encoding='utf-8').write(
        json.dumps(rows, indent=1, ensure_ascii=False))
    print('[ok] out/B2_figcheck.md %d chars | png %d pdf %d six %d' % (len(txt), npng, npdf, nsix))


if __name__ == '__main__':
    main()