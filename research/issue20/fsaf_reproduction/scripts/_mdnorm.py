# -*- coding: utf-8 -*-
"""规范化报告 Markdown：确保每个 `## `/`### ` 标题前有空行；去掉连续 3 个以上空行。"""
import os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def norm(txt):
    lines = txt.split('\n')
    out = []
    for ln in lines:
        if ln.startswith('## ') or ln.startswith('### '):
            while out and out[-1].strip() == '':
                out.pop()
            if out:
                out.append('')
            out.append(ln)
            continue
        if ln.strip() == '---':
            # 分隔线必须独立成段，否则会被 Markdown 当成上一行的 setext 标题下划线
            while out and out[-1].strip() == '':
                out.pop()
            if out:
                out.append('')
            out.append(ln)
            out.append('')
            continue
        out.append(ln)
    txt = '\n'.join(out)
    txt = re.sub(r'\n{3,}', '\n\n', txt)
    if not txt.endswith('\n'):
        txt += '\n'
    return txt


def main():
    for fn in sys.argv[1:]:
        p = fn if os.path.isabs(fn) else os.path.join(HERE, fn)
        t = open(p, encoding='utf-8').read()
        n = norm(t)
        if n != t:
            open(p, 'w', encoding='utf-8').write(n)
            print('%s: %d -> %d chars' % (os.path.basename(p), len(t), len(n)))
        else:
            print('%s: unchanged' % os.path.basename(p))


if __name__ == '__main__':
    main()