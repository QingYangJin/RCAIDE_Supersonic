# -*- coding: utf-8 -*-
"""B2 进度看板：按队列统计 ok/pending，按臂统计剩余工时，输出到 out/b2_progress.md。"""
import os, io, json, time
H = 'D:/RCAIDE/research/fsaf_reproduction'; OUT = os.path.join(H,'out')
RATE = {('gp','EI'):0.043,('gp','PI'):0.043,('gp','GP-UCB'):0.043,('gp','MES'):0.075,
        ('gp','FSAF'):0.109,('gp','iclr2020_MetaBO'):0.082,('gp','MetaBO-T'):0.078,('gp','TAF-ME'):0.258,
        ('bb','EI'):0.033,('bb','PI'):0.034,('bb','GP-UCB'):0.033,('bb','MES'):0.064,
        ('bb','FSAF'):0.097,('bb','iclr2020_MetaBO'):0.078,('bb','MetaBO-T'):0.066,('bb','TAF-ME'):0.290}
def ok(p):
    try: return bool(json.load(io.open(p,encoding='utf-8')).get('ok'))
    except Exception: return False
def arg(j,k):
    a=j['args']; return a[a.index(k)+1] if k in a else None
def est(j):
    kind=arg(j,'--kind'); af=arg(j,'--af'); T=int(arg(j,'--T') or 100); ne=int(arg(j,'--n-episodes') or 100)
    return T*ne*RATE.get((kind,af),0.06)+(260 if af=='FSAF' else 0)
def main():
    lines=['# B2 进度看板','', '生成时间 %s' % time.strftime('%Y-%m-%d %H:%M:%S'), '']
    lines.append('| 队列 | 总 | ok | pending | 剩余串行工时(h) |')
    lines.append('| --- | --- | --- | --- | --- |')
    tot_p=0; tot_h=0.0
    for q in ['_b2q_ext_bb.json','_b2q_eq_all.json']:
        p=os.path.join(OUT,q)
        js=json.load(io.open(p,encoding='utf-8'))
        pend=[j for j in js if not ok(j['out'] if os.path.isabs(j['out']) else os.path.join(H,j['out']))]
        h=sum(est(j) for j in pend)/3600.0
        tot_p+=len(pend); tot_h+=h
        lines.append('| %s | %d | %d | %d | %.1f |' % (q[4:-5], len(js), len(js)-len(pend), len(pend), h))
    lines.append('| **合计** | | | **%d** | **%.1f** |' % (tot_p, tot_h))
    lines += ['', '## 按臂剩余工时（串行）','', '| 行 | 臂 | pending | 工时(h) |','| --- | --- | --- | --- |']
    agg={}
    for q in ['_b2q_ext_bb.json','_b2q_eq_all.json']:
        for j in json.load(io.open(os.path.join(OUT,q),encoding='utf-8')):
            op=j['out'] if os.path.isabs(j['out']) else os.path.join(H,j['out'])
            if ok(op): continue
            k=(arg(j,'--kind'), arg(j,'--af'))
            a=agg.setdefault(k,[0,0.0]); a[0]+=1; a[1]+=est(j)/3600.0
    for k in sorted(agg, key=lambda x:-agg[x][1]):
        lines.append('| %s | %s | %d | %.1f |' % (k[0], k[1], agg[k][0], agg[k][1]))
    txt=chr(10).join(lines)+chr(10)
    io.open(os.path.join(OUT,'b2_progress.md'),'w',encoding='utf-8').write(txt)
    print(txt)
if __name__=='__main__': main()