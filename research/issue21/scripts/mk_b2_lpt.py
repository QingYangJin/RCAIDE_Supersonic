import os,io,json
H=r'D:/RCAIDE/research/fsaf_reproduction'; OUT=os.path.join(H,'out')
RATE={('gp','EI'):0.043,('gp','PI'):0.043,('gp','GP-UCB'):0.043,('gp','MES'):0.075,('gp','FSAF'):0.109,('gp','iclr2020_MetaBO'):0.082,('gp','MetaBO-T'):0.078,('gp','TAF-ME'):0.258,('bb','EI'):0.033,('bb','PI'):0.034,('bb','GP-UCB'):0.033,('bb','MES'):0.064,('bb','FSAF'):0.097,('bb','iclr2020_MetaBO'):0.078,('bb','MetaBO-T'):0.066,('bb','TAF-ME'):0.290}
def ok(p):
    try: return bool(json.load(io.open(p,encoding='utf-8')).get('ok'))
    except Exception: return False
def arg(j,k):
    a=j['args']; return a[a.index(k)+1] if k in a else None
def est(j):
    kind=arg(j,'--kind'); af=arg(j,'--af'); T=int(arg(j,'--T') or 100); ne=int(arg(j,'--n-episodes') or 100)
    return T*ne*RATE.get((kind,af),0.06)+(260 if af=='FSAF' else 0)
for q in ['_b2q_ext_bb.json','_b2q_eq_all.json']:
    p=os.path.join(OUT,q)
    js=json.load(io.open(p,encoding='utf-8'))
    pend=[j for j in js if not ok(j['out'] if os.path.isabs(j['out']) else os.path.join(H,j['out']))]
    pend.sort(key=lambda j:-est(j))
    io.open(p.replace('.json','_lpt.json'),'w',encoding='utf-8').write(json.dumps(pend,ensure_ascii=False,indent=1))
    print(q,'total',len(js),'pending',len(pend),'sum %.1fh'%(sum(est(j) for j in pend)/3600))
    for j in pend[:5]: print('   %.2fh %s'%(est(j)/3600,j['name']))