# -*- coding: utf-8 -*-
"""B2 delivery manifest: 13 cells x 2 modes."""
import os, io, json, hashlib, time

H = os.path.dirname(os.path.abspath(__file__))
EXT = os.path.dirname(H)
FIG = os.path.join(EXT, 'fsaf_benchmark_extended', 'out', 'fig')
B2 = os.path.join(H, 'out', 'b2')
TRAJ = os.path.join(H, 'out', 'b3_traj')
CELLS = [('B01','gp',0,'Matern-3/2 3D'),('B02','gp',1,'Matern-3/2 5D'),
         ('B03','gp',2,'RBF 3D'),('B04','gp',3,'RBF 5D'),
         ('B05','gp',6,'SM[0.2,0.4,0.8] 3D'),('B06','gp',7,'SM[0.2,0.4,0.8] 5D'),
         ('B07','gp',4,'SM[0.3,0.6,0.9] 3D'),('B08','gp',5,'SM[0.3,0.6,0.9] 5D'),
         ('B09','bb',0,'Styblinski-Tang 2D'),('B10','bb',1,'Eggholder 2D'),
         ('B11','bb',2,'Ackley 2D'),('B12','bb',3,'Dixon-Price 7D'),('B13','bb',4,'Powell 10D')]
MODES = [('extended','GP T=200 / BB T=160'),('equal_cost','B=500 real calls')]

def sha(p):
    if not os.path.exists(p): return None
    h = hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda: f.read(1<<20), b''): h.update(b)
    return h.hexdigest()

def rel(p): return os.path.relpath(p,'D:/RCAIDE').replace(chr(92),'/')

def main():
    items = []
    for mode, desc in MODES:
        for code, kind, idx, name in CELLS:
            files = dict(png=os.path.join(FIG,'%s_%s.png'%(code,mode)),
                         pdf=os.path.join(FIG,'%s_%s.pdf'%(code,mode)),
                         csv=os.path.join(B2,'%s_%s_summary.csv'%(code,mode)),
                         md=os.path.join(B2,'%s_%s_summary.md'%(code,mode)),
                         paired=os.path.join(B2,'%s_%s_paired.json'%(code,mode)),
                         traj=os.path.join(TRAJ,'%s_%s.tar.gz'%(code,mode)))
            rec = dict(code=code, kind=kind, idx=idx, name=name, mode=mode, mode_desc=desc, files={}, complete=True)
            for k, p in files.items():
                if os.path.exists(p):
                    rec['files'][k] = dict(path=rel(p), bytes=os.path.getsize(p), sha256=sha(p))
                else:
                    rec['files'][k] = None
                    if k in ('png','pdf','csv','md'): rec['complete'] = False
            rec['config'] = 'a3_eval_all.py --kind %s --idx %d --best-iter 710 --adapt 1 (FSAF)' % (kind, idx)
            items.append(rec)
    n_png = sum(1 for r in items if r['files'].get('png'))
    n_done = sum(1 for r in items if r['complete'])
    out = dict(generated=time.strftime('%Y-%m-%d %H:%M:%S'),
               branch='research/airborne-mission-fsaf-benchmark',
               n_items=len(items), n_png=n_png, n_complete=n_done, items=items)
    jp = os.path.join(H,'out','manifest_B2.json')
    io.open(jp,'w',encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1))
    L = ['# B2 delivery manifest (13 cells x 2 modes)','',
         'generated %s | branch research/airborne-mission-fsaf-benchmark' % out['generated'],'',
         '| cell | name | mode | PNG | PDF | CSV | MD | paired | traj | status |',
         '|---|---|---|---|---|---|---|---|---|---|']
    for r in items:
        f = r['files']
        def cell(k):
            v = f.get(k)
            return ('%d B' % v['bytes']) if v else '-'
        L.append('| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |' % (
            r['code'], r['name'], r['mode'], cell('png'), cell('pdf'), cell('csv'),
            cell('md'), cell('paired'), cell('traj'), 'done' if r['complete'] else 'pending'))
    L.append('')
    L.append('PNG %d/26, complete 5-piece sets %d/26.' % (n_png, n_done))
    mp = os.path.join(H,'out','manifest_B2.md')
    io.open(mp,'w',encoding='utf-8',newline='').write(chr(10).join(L))
    print('written', jp, 'items', len(items), 'png', n_png, 'complete', n_done)
    return 0

if __name__ == '__main__':
    raise SystemExit(main())