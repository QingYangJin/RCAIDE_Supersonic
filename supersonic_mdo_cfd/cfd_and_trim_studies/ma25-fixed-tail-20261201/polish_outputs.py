from pathlib import Path
p=Path('validate.py')
s=p.read_text(encoding='utf-8-sig')
s=s.replace("deflected=pressure('tail-up')","deflected=pressure('tail-up')\nadjusted=pressure('incidence-adjusted')")
s=s.replace("naked_metrics=naked_metrics,tail_metrics=tail_metrics)","naked_metrics=naked_metrics,tail_metrics=tail_metrics,\n           adjusted=adjusted,adjusted_metrics=group_data(adjusted,end['cg'],target))")
s=s.replace("    d_v= (moment_need-3*wing_eff)/moment_eff if moment_eff>0 else None","    rem_need=float(np.sign(moment_need)*max(0.,abs(moment_need)-3*wing_eff))\n    d_v=rem_need/moment_eff if abs(moment_eff)>1e-6 else None")
s=s.replace("residual_at_25_mnm=moment_need-3*wing_eff-25*moment_eff,","residual_at_25_mnm=float(np.sign(rem_need)*max(0.,abs(rem_need)-25*abs(moment_eff))),")
s=s.replace("if tail_metrics:\n    tail_metrics['sm_pct']=(tail_metrics['x_neutral']-end['cg'])*100/MAC\n    tail_metrics['cg_required_5']=tail_metrics['x_neutral']-.05*MAC","for metrics in (tail_metrics,check['adjusted_metrics']):\n    if metrics:\n        metrics['sm_pct']=(metrics['x_neutral']-end['cg'])*100/MAC\n        metrics['cg_required_5']=metrics['x_neutral']-.05*MAC")
p.write_text(s,encoding='utf-8')
p=Path('pressure_components.py')
s=p.read_text(encoding='utf-8-sig').replace("'candidate','tail-up'","'candidate','tail-up','incidence-adjusted'")
p.write_text(s,encoding='utf-8')
p=Path('plot.py')
s=p.read_text(encoding='utf-8-sig').replace("('tail_up','装机尾舵上偏 8°')","('tail_up','V 尾舵上偏 8°'),('adjusted','V 尾 −12.5°')")
p.write_text(s,encoding='utf-8')
p=Path('report.py')
s=p.read_text(encoding='utf-8-sig')
s=s.replace("线性外推的尾舵需求为 **{req}**。按两片尾舵均上偏 25° 外推后，剩余抬头力矩需求为 **{a['residual_at_25_mnm']:.2f} MN·m**。8° 的单次差分没有覆盖 25° 的非线性和分离。","线性外推的尾舵需求为 **{req}**，正值为上偏，负值为下偏。按两片尾舵各 25° 的可用行程外推，剩余力矩需求为 **{a['residual_at_25_mnm']:+.2f} MN·m**。这是用单次上偏割线的线性量级估计。")
s=s.replace("if 'yaw' in cfd:","""ad=cfd['adjusted_metrics']
if ad:
    out+=f'''保留相同平面形和翼型，把 V 尾安装角从 −16° 调到 −12.5°。在同一重心、升力下，零舵压力力矩变为 **{ad['moment_mnm']:+.2f} MN·m**，压力阻力变为 **{ad['pressure_kn']:.1f} kN**，迎角 **{ad['alpha']:.2f}°**，静稳定裕度 **{ad['sm_pct']:.2f}% MAC**。该对照用于选定安装角方向。调整安装角后仍须验证舵偏下的纵向和航向导数。

'''
if 'yaw' in cfd:""")
s=s.replace('报告静态轮轴力矩和瞬时垂向支承。','计算轮轴力矩和瞬时垂向支承。')
p.write_text(s,encoding='utf-8')
