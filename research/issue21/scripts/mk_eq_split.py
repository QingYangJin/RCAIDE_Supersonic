import os,io,json
OUT=r'D:/RCAIDE/research/fsaf_reproduction/out'
H=r'D:/RCAIDE/research/fsaf_reproduction'
def ok(p):
    try: return bool(json.load(io.open(p,encoding='utf-8')).get('ok'))
    except Exception: return False
def arg(j,k):
    a=j['args']; return a[a.index(k)+1] if k in a else None
js=json.load(io.open(os.path.join(OUT,'_b2q_eq_all_lpt.json'),encoding='utf-8'))
pend=[j for j in js if not ok(j['out'] if os.path.isabs(j['out']) else os.path.join(H,j['out']))]
heavy=[j for j in pend if arg(j,'--kind')=='bb' and arg(j,'--af')=='TAF-ME']
light=[j for j in pend if not (arg(j,'--kind')=='bb' and arg(j,'--af')=='TAF-ME')]
for name,arr in [('_b2q_eq_heavy.json',heavy),('_b2q_eq_light.json',light)]:
    io.open(os.path.join(OUT,name),'w',encoding='utf-8').write(json.dumps(arr,ensure_ascii=False,indent=1))
    print(name,len(arr))
    for j in arr[:3]: print('   ',j['name'])