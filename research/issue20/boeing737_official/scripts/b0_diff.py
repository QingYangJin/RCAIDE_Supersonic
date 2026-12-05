# -*- coding: utf-8 -*-
"""B0: 仓库版(ec65e5a9) vs 官网版(notebook) 737 脚本的逐函数结构化差异。
用 ast 抽取每个函数体内的赋值目标与右侧源码文本，做键集合与值对比。"""
import ast, os, json, difflib, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = r'D:/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py'
OFFI = os.path.join(HERE, 'Boeing_737_800_official.py')

def funcs(path):
    src = open(path, encoding='utf-8').read()
    tree = ast.parse(src)
    out = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            out[node.name] = dict(
                lineno=node.lineno,
                end=node.end_lineno,
                src=ast.get_source_segment(src, node),
                assigns=collect(node),
            )
    return out, src

def collect(fn):
    """收集 function 内所有形如 a.b.c = <expr> 的赋值：key -> (lineno, expr_src)"""
    res = {}
    class V(ast.NodeVisitor):
        def visit_Assign(self, node):
            for t in node.targets:
                k = path_of(t)
                if k:
                    res.setdefault(k, []).append(dict(line=node.lineno,
                        expr=ast.unparse(node.value)[:200]))
        def visit_Call(self, node):
            # 记录函数调用（append_component 等）
            self.generic_visit(node)
    def path_of(t):
        parts = []
        while isinstance(t, ast.Attribute):
            parts.append(t.attr); t = t.value
        if isinstance(t, ast.Name):
            parts.append(t.id)
            return '.'.join(reversed(parts))
        return None
    V().visit(fn)
    return res

R, rsrc = funcs(REPO)
O, osrc = funcs(OFFI)

report = {k: dict(repo=dict(lineno=v['lineno'], end=v['end'], n_assign=len(v['assigns'])),
                  offi=dict(lineno=O[k]['lineno'], end=O[k]['end'], n_assign=len(O[k]['assigns'])))
          if k in O else dict(repo=dict(lineno=v['lineno'], end=v['end'], n_assign=len(v['assigns'])), offi=None)
          for k, v in R.items()}
print('函数集合对比:')
for k in sorted(set(R) | set(O)):
    print('  %-20s repo=%-5s offi=%-5s' % (k, R[k]['lineno'] if k in R else '-', O[k]['lineno'] if k in O else '-'))

print()
print('=' * 70)
print('vehicle_setup 质量/尺寸输入对比（只列两侧都有的路径，值不同）')
print('=' * 70)
for fn in ('vehicle_setup', 'configs_setup', 'mission_setup'):
    if fn not in R or fn not in O:
        continue
    ra, oa = R[fn]['assigns'], O[fn]['assigns']
    keys = sorted(set(ra) | set(oa))
    diffs = []
    for k in keys:
        rv = ra.get(k, [{}])[0].get('expr') if k in ra else None
        ov = oa.get(k, [{}])[0].get('expr') if k in oa else None
        if rv != ov:
            diffs.append((k, rv, ov))
    print()
    print('### %s : %d 个键，%d 处差异' % (fn, len(keys), len(diffs)))
    for k, rv, ov in diffs[:80]:
        print('  %-52s' % k)
        print('      repo: %s' % rv)
        print('      offi: %s' % ov)
json.dump({k: dict(repo=bool(k in R), offi=bool(k in O)) for k in sorted(set(R)|set(O))},
          open(os.path.join(HERE, 'b0_funcmap.json'), 'w'), indent=1)
