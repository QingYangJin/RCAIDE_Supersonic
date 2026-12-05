# -*- coding: utf-8 -*-
"""B0 聚焦差异：质量输入、质量上限、任务段定义、构型、求解器设置。"""
import ast, os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = r'D:/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py'
OFFI = os.path.join(HERE, 'Boeing_737_800_official.py')

def parse(path):
    src = open(path, encoding='utf-8').read()
    return ast.parse(src), src

def assign_map(tree, src, fname):
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fname), None)
    res = {}
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                k = _p(t)
                if k:
                    res[k] = (node.lineno, ast.unparse(node.value))
    return res

def _p(t):
    parts = []
    while isinstance(t, ast.Attribute):
        parts.append(t.attr); t = t.value
    if isinstance(t, ast.Name):
        parts.append(t.id); return '.'.join(reversed(parts))
    return None

tr, sr = parse(REPO)
to, so = parse(OFFI)

print('#' * 78)
print('# 1. 顶层质量输入（vehicle.mass_properties.*）')
print('#' * 78)
R = assign_map(tr, sr, 'vehicle_setup'); O = assign_map(to, so, 'vehicle_setup')
for k in sorted(set(R) | set(O)):
    if 'mass_properties' in k or 'flight_envelope.design_range' in k or 'number_of_passengers' in k or k.endswith('reference_area'):
        rv = R.get(k, (None, None))[1]; ov = O.get(k, (None, None))[1]
        flag = '  ' if rv == ov else '→ '
        print('%s%-42s repo=%-32s offi=%s' % (flag, k.replace('vehicle.',''), rv, ov))

print()
print('#' * 78)
print('# 2. 任务段（mission_setup）')
print('#' * 78)
Rm = assign_map(tr, sr, 'mission_setup'); Om = assign_map(to, so, 'mission_setup')
# 统计 Segment 类型
import re
def segs(path, src):
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name=='mission_setup')
    body = ast.get_source_segment(src, fn)
    # 找 segment = RCAIDE...Segment 类型
    types = re.findall(r"=\s*(RCAIDE\.Library\.Mission\.Segments\.[A-Za-z_.]+)\(\)", body)
    tags  = re.findall(r"\.tag\s*=\s*['\"]([^'\"]+)['\"]", body)
    return types, tags
rt, rtags = segs(REPO, sr)
ot, otags = segs(OFFI, so)
print('repo  : %d 段 %s' % (len(rtags), rtags))
print('offi  : %d 段 %s' % (len(otags), otags))
print()
print('段定义关键参数（tag / Segment 类型 / 目标值）:')
for name, path, src in (('REPO', REPO, sr), ('OFFI', OFFI, so)):
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name=='mission_setup')
    body = ast.get_source_segment(src, fn)
    print('---', name, '---')
    cur = None
    for line in body.splitlines():
        L = line.strip()
        m = re.search(r"\.tag\s*=\s*['\"]([^'\"]+)['\"]", L)
        if m:
            print('  [%s]' % m.group(1))
        if any(w in L for w in ('analyses.', 'altitude_start', 'altitude_end', 'speed', 'rate', 'distance', 'elapsed_time', 'true_airspeed', 'velocity', 'mach', 'current_mach')):
            if 'Segment' not in L and 'RCAIDE.Library.Components' not in L:
                print('     ', L[:130])

print()
print('#' * 78)
print('# 3. 求解器/分析设置（base_analysis）')
print('#' * 78)
for name, path, src in (('REPO', REPO, sr), ('OFFI', OFFI, so)):
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name=='base_analysis')
    body = ast.get_source_segment(src, fn)
    print('---', name, '---')
    for line in body.splitlines():
        L = line.strip()
        if L and not L.startswith('#') and ('=' in L or 'append' in L or 'RCAIDE.Framework.Analyses' in L):
            print('  ', L[:120])
