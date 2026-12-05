import json, os
P='out/_a3jobs_fsaf710_adapt_all.json'
J=json.load(open(P,encoding='utf-8'))
def key(j):
    a=j['args'];
    kind=a[a.index('--kind')+1]; li=int(a[a.index('--li')+1]); idx=int(a[a.index('--idx')+1])
    # 优先级：li0 优先（Table2 对账 + C1 断言需要），GP 先于 BB，li 越小越前
    return (0 if li==0 else 1, 0 if kind=='gp' else 1, li, idx)
J2=sorted(J,key=key)
json.dump(J2,open(P,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
print('reordered', len(J2))
print('first5:', [j['name'] for j in J2[:5]])
print('last3:', [j['name'] for j in J2[-3:]])