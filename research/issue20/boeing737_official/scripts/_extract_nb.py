# -*- coding: utf-8 -*-
"""从 737_tutorial_code.txt 抽取 notebook 代码块（跳过输出块 20/21），拼成可运行脚本。
主流程用 BLOCK 19 原文，仅插入计时与 pickle 保存，保证「原样运行官网教程」。"""
import re
src = open(r'D:/RCAIDE/research/boeing737_official/_docs/737_tutorial_code.txt', encoding='utf-8').read()
parts = re.split(r'^#### BLOCK (\d+) ####\s*$', src, flags=re.M)
blocks = {}
for i in range(1, len(parts), 2):
    blocks[int(parts[i])] = parts[i+1]
order = [1, 3, 5, 7, 9, 11, 13, 15, 17]
out = []
for b in order:
    out.append('# ' + '=' * 70)
    out.append('# BLOCK %d' % b)
    out.append('# ' + '=' * 70)
    out.append(blocks[b].strip('\n'))

main = blocks[19]
assert 'results = missions.base_mission.evaluate()' in main
main = main.replace(
    'results = missions.base_mission.evaluate()',
    'import time as _time\n_t0 = _time.time()\nresults = missions.base_mission.evaluate()\n'
    'print("WALL_SECONDS %.3f" % (_time.time() - _t0), flush=True)')
main = main.replace(
    'plot_mission(results)',
    'import pickle\n'
    'pickle.dump(results, open("official_results.pkl", "wb"))\n'
    'print("RESULTS_PICKLED", flush=True)\n'
    'plot_mission(results)')
out.append('# ' + '=' * 70)
out.append('# BLOCK 19 (main, 原文 + 计时/pickle 插入)')
out.append('# ' + '=' * 70)
out.append(main.strip('\n'))
txt = '\n'.join(out) + '\n'
open(r'D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py', 'w', encoding='utf-8', newline='\n').write(txt)
print('written', len(txt), 'chars')
print('WALL' in txt, 'pickle.dump' in txt)
