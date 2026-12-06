# -*- coding: utf-8 -*-
"""Idempotent: when 3x300 seed sweep is done, rewrite the D2 bullet in issue20_README.md."""
import io, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
README = os.path.join(os.path.dirname(HERE), 'issue20_README.md')

summ = {}
p = os.path.join(OUT, 'a1_seed_summary_300.json')
if os.path.exists(p):
    try:
        summ = json.load(io.open(p, encoding='utf-8'))
    except Exception:
        summ = {}
cs = (summ or {}).get('cross_seed') or {}
n = int(cs.get('n') or 0)
iters = int((summ or {}).get('iters') or 0)

if n < 3 or iters < 300:
    print('[skip] 300-sweep not ready (n=%d iters=%d)' % (n, iters))
    raise SystemExit(0)

_sd = summ.get('seeds') or {}
seeds = []
if isinstance(_sd, dict):
    for _k in sorted(_sd, key=lambda x: int(x)):
        _v = _sd[_k] or {}
        _m = (_v.get('avg_ep_reward_tail') or {}).get('mean')
        seeds.append('seed%s=%.2f' % (_k, _m or 0))
seedtxt = '、'.join(seeds) if seeds else ''

new_bullet = ('- **跨 seed 复验（D2，已闭环）**：3 个独立 seed 各 **%d 轮**（与主训练同配置、仅 seed 不同）全部跑完，'
              '末段 avg_ep_reward（末 10 个 checkpoint 均值）跨 seed **mean=%.2f、sd=%.2f、CV=%.1f%%**，'
              'range=[%.2f, %.2f]（n=%d）%s。' % (iters, cs.get('mean') or 0, cs.get('stdev') or 0,
                                                   (cs.get('cv') or 0) * 100, cs.get('min') or 0,
                                                   cs.get('max') or 0, n,
                                                   ('；逐 seed：' + seedtxt) if seedtxt else ''))

txt = io.open(README, encoding='utf-8').read()
lines = txt.split(chr(10))
hit = -1
for i, ln in enumerate(lines):
    if ln.startswith('- **跨 seed'):
        hit = i
        break
if hit < 0:
    print('[skip] anchor line not found')
    raise SystemExit(0)
lines[hit] = new_bullet
io.open(README, 'w', encoding='utf-8', newline='').write(chr(10).join(lines))
print('[ok] README D2 bullet rewritten (n=%d iters=%d)' % (n, iters))