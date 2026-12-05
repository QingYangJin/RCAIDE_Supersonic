import os,re,json,glob
P='D:/RCAIDE/research/fsaf_reproduction'
txt=open(os.path.join(P,'paper/fsaf_text.txt'),encoding='utf-8',errors='replace').read().splitlines()
s3=s5=None
for i,l in enumerate(txt):
    if 'SM periods=' in l and 'RBF 3D' in l: s3=i
    if 'SM periods=' in l and 'RBF 5D' in l: s5=i
def parse_block(start):
    names=['SM0204','SM0306','RBF','Matern32']
    data={}
    i=start+2
    while i<len(txt) and i<start+45:
        l=txt[i].strip()
        m=re.match(r'^(FSAF|MetaBO-T|MetaBO|EI|PI|GP-UCB|MES)\s+(25|50|75|90)%\s+(.*)$',l)
        if m:
            af=m.group(1); q=int(m.group(2)); rest=m.group(3)
            nums=[float(x) for x in re.findall(r'-?\d+\.\d+',rest)]
            if len(nums)!=8: raise SystemExit('bad '+l)
            for j,nm in enumerate(names):
                data[(af,nm,q)]=(nums[2*j],nums[2*j+1])
        elif l.startswith('====='): break
        i+=1
    return data
D3=parse_block(s3); D5=parse_block(s5)
md=open(os.path.join(P,'out/a3_table2_author.md'),encoding='utf-8').read()
rep={};cur=None
for l in md.splitlines():
    h=re.match(r'^## (\S+?)（',l)
    if h: cur=h.group(1); continue
    if cur and l.startswith('|') and '---' not in l and not l.startswith('| AF'):
        cells=[c.strip() for c in l.strip('|').split('|')]
        if len(cells)!=6: continue
        af=cells[0]
        if af not in ('FSAF','MetaBO','EI','PI','GP-UCB','MES'): continue
        vals={}
        for qi,q in enumerate([25,50,75,90]):
            c=cells[1+qi]
            if c=='-': continue
            parts=c.split('/')
            if len(parts)!=2: continue
            mine=[float(x) for x in re.findall(r'-?\d+\.\d+',parts[0])]
            ours=[float(x) for x in re.findall(r'-?\d+\.\d+',parts[1])]
            if len(mine)==2 and len(ours)==2: vals[q]=(tuple(mine),tuple(ours))
        rep[(cur,af)]=vals
# 论文原表里 50% 行的「论文值」才是论文自身的数；上面 rep 的 mine 已来自 parse_paper 的论文列
CELLMAP={'Matern32_3D':('Matern32',D3,(25,50)),'RBF_3D':('RBF',D3,(25,50)),
         'SM0306_3D':('SM0306',D3,(25,50)),'SM0204_3D':('SM0204',D3,(25,50)),
         'Matern32_5D':('Matern32',D5,(50,100)),'RBF_5D':('RBF',D5,(50,100)),
         'SM0306_5D':('SM0306',D5,(50,100)),'SM0204_5D':('SM0204',D5,(50,100))}
ORDER=['Matern32_3D','RBF_3D','SM0306_3D','SM0204_3D','Matern32_5D','RBF_5D','SM0306_5D','SM0204_5D']
AFS=['FSAF','MetaBO','EI','PI','GP-UCB','MES']
NOTE={'Matern32_3D|FSAF':'300 轮档（710 未到）','Matern32_3D|MetaBO':'作者 1200 轮权重','RBF_3D|MetaBO':'作者 1200 轮权重','Matern32_5D|MetaBO':'作者 1200 轮权重'}
out=[]
out.append('### 3.2 逐格结果（论文值 → 复现值，author 口径 p50 × 100）')
out.append('')
out.append('论文 Table 2 每格给出该函数在**两个 step** 上的 p50（3D 取 step 25 / 50，5D 取 step 50 / 100）。下表逐格列出「论文 p50 → 复现 p50」；末列是该格两个 step 的最大绝对偏差。')
out.append('')
for cell in ORDER:
    nm,src,steps=CELLMAP[cell]
    out.append('**%s**（step %d / %d）'%(cell.replace('_',' '),steps[0],steps[1]))
    out.append('')
    out.append('| AF | step %d | step %d | max｜Δ｜ | 备注 |'%(steps[0],steps[1]))
    out.append('|---|---|---|---|---|')
    any_row=False;mx=0.0
    for af in AFS:
        v=rep.get((cell,af))
        if not v or 50 not in v: continue
        (m1,m2),(o1,o2)=v[50]
        any_row=True
        d=max(abs(o1-m1),abs(o2-m2)); mx=max(mx,d)
        out.append('| %s | %.2f → %.2f | %.2f → %.2f | %.2f | %s |'%(af,m1,o1,m2,o2,d,NOTE.get(cell+'|'+af,'')))
    if not any_row: out.append('| （无数据） | — | — | — | — |')
    out.append('')
open(os.path.join(P,'_a3_table2_inline.md'),'w',encoding='utf-8').write('\n'.join(out)+'\n')
print('ok',os.path.getsize(os.path.join(P,'_a3_table2_inline.md')))