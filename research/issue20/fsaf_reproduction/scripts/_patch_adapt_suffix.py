
import io, os
p = r'D:/RCAIDE/research/fsaf_reproduction/a3_adapt_all.py'
s = io.open(p, encoding='utf-8').read()
print('has suffix:', '--suffix' in s)

# 1) add --suffix arg
old_arg = '    ap.add_argument("--force", type=int, default=0)\n'
new_arg = ('    ap.add_argument("--force", type=int, default=0)\n'
           '    ap.add_argument("--suffix", default="",\n'
           '                    help="隔离用后缀（如 _b1000）；正式 710 档必须为空")\n')
assert old_arg in s
s = s.replace(old_arg, new_arg, 1)

# 2) pass suffix to a3_adapt.py and into out json name
old_out = '        out = os.path.join(HERE, "out", "a3_adapt_%s%d.json" % (kind, idx))\n'
new_out = '        out = os.path.join(HERE, "out", "a3_adapt_%s%d%s.json" % (kind, idx, a.suffix))\n'
assert old_out in s
s = s.replace(old_out, new_out, 1)

old_cmd = '               "--out", out, "--force", str(a.force)]\n'
new_cmd = '               "--out", out, "--force", str(a.force), "--suffix", a.suffix]\n'
assert old_cmd in s
s = s.replace(old_cmd, new_cmd, 1)

# 3) print banner includes suffix
old_b = '    print("[adapt] %d tasks best_iter=%d shot_step=%d" % (len(tasks), a.best_iter, a.shot_step), flush=True)\n'
new_b = '    print("[adapt] %d tasks best_iter=%d shot_step=%d suffix=%r" % (len(tasks), a.best_iter, a.shot_step, a.suffix), flush=True)\n'
assert old_b in s
s = s.replace(old_b, new_b, 1)

io.open(p, 'w', encoding='utf-8', newline='\n').write(s)
print('patched a3_adapt_all.py')
