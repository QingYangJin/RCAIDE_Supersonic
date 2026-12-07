# -*- coding: utf-8 -*-
'''A 系列交付清单：为 Issue #21 A3「每图独立 PNG+PDF+CSV/JSON+配置」逐图登记数据来源。
输出 out/manifest_A.json + out/manifest_A.md。'''
import os, json, glob, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
BT = chr(96)

FIGS = [
    ('A2-1', '高度-航程', 'A2_altitude_range', 'a2_results.json'),
    ('A2-2', 'TAS/CAS/Mach-航程', 'A2_speed_range', 'a2_results.json'),
    ('A2-3', '质量-航程', 'A2_mass_range', 'a2_results.json'),
    ('A2-4', '累计油耗-航程', 'A2_cumfuel_range', 'a2_results.json'),
    ('A2-5', '各段耗油柱状', 'A2_seg_fuel', 'a2_results.json'),
    ('A2-6', '推力/阻力/油门/残差', 'A2_thrust_throttle', 'a2_results.json'),
    ('A3-1', '扰动矩阵六组敏感性', 'A3_sensitivity', 'a3/*.json'),
    ('A3-2', '油门/推力包线越界', 'A3_throttle', 'a3/*.json + a3_check.json'),
]
CSV_MAP = {
    'A2-1': ['csv/A2_profile.csv', 'csv/A2_segments.csv'],
    'A2-2': ['csv/A2_profile.csv'],
    'A2-3': ['csv/A2_profile.csv'],
    'A2-4': ['csv/A2_profile.csv'],
    'A2-5': ['csv/A2_segments.csv'],
    'A2-6': ['csv/A2_profile.csv', 'csv/A2_segments.csv'],
    'A3-1': ['csv/a3_matrix.csv'],
    'A3-2': ['csv/A3_throttle_limits.csv'],
}


def info(p):
    if not os.path.exists(p):
        return {'path': p, 'exists': False}
    b = open(p, 'rb').read()
    return {'path': p, 'exists': True, 'bytes': len(b), 'sha256': hashlib.sha256(b).hexdigest()}


def main():
    man = []
    for fid, name, stem, src in FIGS:
        png = os.path.join(OUT, 'fig', stem + '.png')
        pdf = os.path.join(OUT, 'fig', stem + '.pdf')
        rec = {'id': fid, 'name': name,
               'png': info(png), 'pdf': info(pdf),
               'csv': [info(os.path.join(OUT, c)) for c in CSV_MAP[fid]],
               'raw_source': src,
               'config': 'A0 冻结值（见 report_h2_A0.md 第 2.3/3 节）' if fid.startswith('A2') else 'a3/*.json 的 cfg 字段（逐例）'}
        man.append(rec)
    out = os.path.join(OUT, 'manifest_A.json')
    json.dump(man, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[MANIFEST] wrote %s (%d figs)' % (out, len(man)))

    L = ['# A 系列图数据清单（Issue #21 A3 逐图交付）', '',
         '| 图号 | 名称 | PNG | PDF | CSV | 原始 JSON | 字节 |', '|---|---|---|---|---|---|---|']
    for r in man:
        bs = r['png'].get('bytes', 0)
        L.append('| %s | %s | %s | %s | %s | %s | %s |'
                 % (r['id'], r['name'],
                    ('OK' if r['png']['exists'] else 'MISSING'),
                    ('OK' if r['pdf']['exists'] else 'MISSING'),
                    ('OK' if all(c['exists'] for c in r['csv']) else 'MISSING'),
                    BT + r['raw_source'] + BT, str(bs)))
    L.append('')
    L.append('每张图的 PNG/PDF 与 CSV 均按图号独立可查；CSV 为逐点/逐段/逐算例原始数值，JSON 为求解器直接输出（不经手抄）。')
    p = os.path.join(OUT, 'manifest_A.md')
    open(p, 'w', encoding='utf-8', newline='\n').write('\n'.join(L) + '\n')
    print('[MANIFEST] wrote %s' % p)
    for r in man:
        print('  %-5s %-24s png=%s pdf=%s csv=%s' % (r['id'], r['name'], r['png'].get('bytes'), r['pdf'].get('bytes'), [c.get('bytes') for c in r['csv']]))


if __name__ == '__main__':
    main()