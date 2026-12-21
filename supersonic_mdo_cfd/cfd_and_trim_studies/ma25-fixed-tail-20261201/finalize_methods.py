from pathlib import Path
p=Path('validate.py')
s=p.read_text(encoding='utf-8-sig')
s=s.replace("""    a=[r['alpha_deg'] for r in data]
    x=lambda k:np.polyfit(a,[r[k] for r in data],1)
    if len(data)<2 or not all(r['stable'] for r in data):
        return None""","""    data=sorted((r for r in data if r['stable']),key=lambda r:r['alpha_deg'])
    if len(data)<2:
        return None
    index=np.searchsorted([r['CL'] for r in data],cl)
    index=int(np.clip(index,1,len(data)-1))
    data=data[index-1:index+1]
    a=[r['alpha_deg'] for r in data]
    x=lambda k:np.polyfit(a,[r[k] for r in data],1)""")
s=s.replace("dcd_dalpha=(tail[1]['CD']-tail[0]['CD'])/(tail[1]['alpha_deg']-tail[0]['alpha_deg'])",
"""    # The 8 degree perturbation is at 5.5 degrees. Prefer the interval
    # immediately above it because this deflection increases matched alpha.
    pairs=sorted([r for r in tail if r['alpha_deg']>=angle],key=lambda r:r['alpha_deg'])
    if len(pairs)<2:
        pairs=tail[-2:]
    dcd_dalpha=(pairs[1]['CD']-pairs[0]['CD'])/(pairs[1]['alpha_deg']-pairs[0]['alpha_deg'])""".lstrip())
s=s.replace("""if tail_metrics and naked_metrics:""","""if tail_metrics and check['adjusted_metrics']:
    first,second=tail_metrics,check['adjusted_metrics']
    f=(-.8-first['moment_mnm'])/(second['moment_mnm']-first['moment_mnm'])
    check['incidence_trim']={'fraction':f,'incidence_deg':-16+3.5*f,
                             'alpha':first['alpha']+f*(second['alpha']-first['alpha']),
                             'pressure_kn':first['pressure_kn']+f*(second['pressure_kn']-first['pressure_kn']),
                             'x_neutral':first['x_neutral']+f*(second['x_neutral']-first['x_neutral'])}
if tail_metrics and naked_metrics:""")
p.write_text(s,encoding='utf-8')
p=Path('report.py')
s=p.read_text(encoding='utf-8-sig')
s=s.replace("回转","转动")
s=s.replace("压力俯仰力矩 {installed['moment_mnm']:+.2f} MN·m","压力俯仰力矩 {installed['moment_mnm']:+.2f} MN·m")
s=s.replace("req=f\"{a['required_tail_up_deg']:.1f}°\" if a['required_tail_up_deg'] is not None else '当前试算方向无法闭合'",
"""req=(f"{a['required_tail_up_deg']:+.1f}°" if a['required_tail_up_deg'] is not None
         and abs(a['required_tail_up_deg'])<50 else '超过可用行程')""")
s=s.replace("调整安装角后仍须验证舵偏下的纵向和航向导数。","调整安装角后仍须验证舵偏下的纵向和航向导数。")
s=s.replace("if 'yaw' in cfd:", """i=cfd.get('incidence_trim')
if i and 0<=i['fraction']<=1:
    sm=100*(i['x_neutral']-xhi)/MAC
    out+=f'''以 +0.8 MN·m 的推进力矩为中心值，两算例的等升力力矩插值得零舵巡航安装角 **{i['incidence_deg']:.2f}°**，迎角 **{i['alpha']:.2f}°**，压力阻力约 **{i['pressure_kn']:.1f} kN**，静裕度约 **{sm:.1f}% MAC**。因此可先用这个安装角作为下一轮配平起点。该安装角由两组算例插值获得。

'''
if (here/'pressure-components.csv').is_file():
    comp=[v for v in s.rows(here/'pressure-components.csv') if v['variant']=='candidate'
          and float(v['alpha'])==5.5 and float(v['beta'])==0.]
    if comp:
        out+='''装机迎角 5.5°、零舵压力分项如下。力矩取本次重心，抬头为正。

| 部件 | 升力 kN | 俯仰力矩 MN·m |
|---|---:|---:|
'''
        for v in comp:
            name={'front':'乘波前体','wing':'主翼和翼身融合段','body':'后续机身','vtail':'V 尾','fins':'固定双腹鳍','total':'合计'}[v['component']]
            out+=f"| {name} | {float(v['lift_kn']):+.1f} | {float(v['moment_mnm']):+.2f} |\\n"
        out+='\\n'
if 'yaw' in cfd:""")
p.write_text(s,encoding='utf-8')
