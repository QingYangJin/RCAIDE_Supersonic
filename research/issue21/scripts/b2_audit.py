import os, json, glob
H='D:/RCAIDE/research/fsaf_reproduction'
B2=os.path.join(H,'out','b2')
B1=os.path.join(H,'out','b1')
CELLS={'B01':('gp',0),'B02':('gp',1),'B03':('gp',2),'B04':('gp',3),'B05':('gp',6),'B06':('gp',7),'B07':('gp',4),'B08':('gp',5),'B09':('bb',0),'B10':('bb',1),'B11':('bb',2),'B12':('bb',3),'B13':('bb',4)}
NINIT_GP=10
NINIT_BB=[5,5,0,0,10]
EQ=['FSAF','iclr2020_MetaBO','EI','PI','GP-UCB','MES','TAF-ME']
rows=[]
def load(p):
    try:
        d=json.load(open(p,encoding='utf-8'))
        return d if isinstance(d,dict) else None
    except Exception:
        return None
for code,(kind,idx) in CELLS.items():
    ni = NINIT_GP if kind=='gp' else NINIT_BB[idx]
    for mode in ('extended','equal_cost'):
        want_T = (200 if kind=='gp' else 160) if mode=='extended' else None
        arms = (['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES'] + ([] if kind=='gp' else ['TAF-ME'])) if mode=='extended' else EQ
        for af in arms:
            pat = (('b2_%s_%d_%s.json' % (kind,idx,af), 'b2x_%s_%d_%s.json' % (kind,idx,af)) if mode=='extended' else ('b2e_%s_%d_%s.json' % (kind,idx,af),))
            p=None
            for q in pat:
                fp=os.path.join(B2,q)
                if os.path.exists(fp): p=fp; break
            if p is None: continue
            d=load(p)
            if d is None: rows.append((code,mode,af,'BADJSON','','')); continue
            T=d.get('T'); ne=d.get('n_episodes'); tr=d.get('trajectories') or []
            lens=[len(t) for t in tr]
            exp_T = want_T if mode=='extended' else (500 - ni - (250 if af=='FSAF' else 0))
            prob=[]
            if d.get('ok') is not True: prob.append('notok')
            if exp_T is not None and T!=exp_T: prob.append('T=%s!=%s' % (T,exp_T))
            if ne!=(100 if kind=='gp' else 200): prob.append('ne=%s' % ne)
            if len(tr)!=ne: prob.append('ntraj=%d' % len(tr))
            if lens and (min(lens)!=T or max(lens)!=T): prob.append('trajlen=%d..%d' % (min(lens),max(lens)))
            sd=d.get('seeds') or []
            if len(sd)!=ne: prob.append('nseeds=%d' % len(sd))
            if len(set(sd))!=len(sd): prob.append('dupseed')
            q50=d.get('q50_by_step') or []
            if len(q50)!=T: prob.append('q50len=%d' % len(q50))
            rows.append((code,mode,af,('OK' if not prob else ';'.join(prob)), str(T), str(len(tr))))
ok=sum(1 for r in rows if r[3]=='OK')
out=['# B2 结果数据完整性审计','', '生成 %s' % __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M'), '', '检查项：ok 标志 / T 是否符合协议 / n_episodes / 轨迹条数与长度 / seeds 数量与唯一性 / q50 长度。','']
out.append('共审计 %d 个结果文件，通过 %d，异常 %d' % (len(rows), ok, len(rows)-ok));
out.append('')
bad=[r for r in rows if r[3]!='OK']
if bad:
    out.append('## 异常清单')
    out.append('');
    out.append('| 格 | 模式 | 臂 | 问题 | T | 轨迹 |')
    out.append('|---|---|---|---|---|---|')
    for r in bad: out.append('| %s | %s | %s | %s | %s | %s |' % r)
else:
    out.append('无异常：全部结果文件的 T / n_episodes / 轨迹长度 / seeds / q50 长度与协议一致。')
open(os.path.join(H,'out','B2_audit.md'),'w',encoding='utf-8').write('\n'.join(out))
for r in bad: print(r)
print('[audit] rows=%d ok=%d bad=%d' % (len(rows), ok, len(rows)-ok))