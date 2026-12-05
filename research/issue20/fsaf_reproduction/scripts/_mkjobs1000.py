
import io, json, os
HERE = r'D:/RCAIDE/research/fsaf_reproduction'
GP_DIMS = [3, 5, 3, 5, 3, 5, 3, 5]
GP_KERNELS = ["Matern32", "Matern32", "RBF", "RBF", "SM", "SM", "SM", "SM"]
BB_F_TYPES = ["STYBLINSKI_TANG", "egg", "ackley", "DIXON_PRICE", "POWELL"]
BB_DIMS = [2, 2, 2, 7, 10]
SUF = '_b1000'

src = os.path.join(HERE, 'out/_a3jobs_fsaf710_adapt_all.json')
L = json.load(io.open(src, encoding='utf-8'))
out = []
for j in L:
    a = list(j['args'])
    for i, v in enumerate(a):
        if v == '--best-iter':
            a[i+1] = 1000
        if v == '--adapt':
            a[i+1] = 0
    kind = a[a.index('--kind')+1]
    idx = int(a[a.index('--idx')+1])
    li = int(a[a.index('--li')+1])
    if li > 0:
        if kind == 'gp':
            shot = 'shota3_gp%d_%s%d%s' % (idx, GP_KERNELS[idx], GP_DIMS[idx], SUF)
        else:
            shot = 'shota3_bb%d_%s%d%s' % (idx, BB_F_TYPES[idx], BB_DIMS[idx], SUF)
        a = a + ['--shot-dir', shot]
    name = j['name'].replace('a3_', 'a3b1000_')
    outp = 'out/a3res/' + name + '.json'
    out.append({'name': name, 'out': outp, 'args': a})
dst = os.path.join(HERE, 'out/_a3jobs_fsaf1000_adapt_all.json')
json.dump(out, io.open(dst, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
n_li0 = sum(1 for o in out if int(o['args'][o['args'].index('--li')+1]) == 0)
print('wrote', len(out), 'li0=', n_li0, 'liN=', len(out)-n_li0)
print(json.dumps(out[0], ensure_ascii=False))
print(json.dumps([o for o in out if 'li5' in o['name']][0], ensure_ascii=False))
