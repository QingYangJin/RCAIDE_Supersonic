from pathlib import Path
import json
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib import font_manager
import screen as s

here=Path(__file__).resolve().parent
font_manager.fontManager.addfont(r'C:\Windows\Fonts\simhei.ttf')
plt.rcParams.update({'font.family':['SimHei','DejaVu Sans'],'font.size':11,'axes.unicode_minus':False,
                     'axes.spines.top':False,'axes.spines.right':False})
colors={'wing':'#879bb4','body':'#b0bdcb','vt':'#16758a','fin':'#b74b24','front':'#718c68'}
names={'wing':'下折翼尖与机翼','body':'机身','nacelles':'短舱包络','fin':'固定腹鳍','v_tail':'V 尾'}
with np.load(here/('recommended' if (here/'recommended'/'tagged-source-surface.npz').exists() else 'candidate')/'tagged-source-surface.npz') as stock:
    verts=stock['points'][stock['triangles']]
    tag=stock['regions']
c=np.array([colors['vt'] if t.startswith('vertical_tail') else colors['fin'] if t.startswith('ventral_fin')
  else colors['wing'] if t in ('main_wing','wing_body_fairing') else colors['front']
  if t.startswith('forebody') else colors['body'] for t in tag])
plot_geo, axes=plt.subplots(2,2,figsize=(14,8),layout='constrained')
for ax,(u,v,w,sg,xlab,ylab,title) in zip(axes.flat,
    [(0,1,2,1,'机身站位 x / m','横向 y / m','俯视'),
     (0,2,1,-1,'机身站位 x / m','竖向 z / m','侧视'),
     (1,2,0,1,'横向 y / m','竖向 z / m','后视')]):
    ids=np.argsort(verts[:,:,w].mean(axis=1)*sg)
    pv=verts[ids][:,:,[u,v]]
    ax.add_collection(PolyCollection(pv,facecolors=c[ids],edgecolors='face',linewidths=.15,rasterized=True))
    ax.autoscale()
    ax.set_aspect('equal',adjustable='box')
    ax.set(xlabel=xlab,ylabel=ylab,title=title)
    ax.grid(alpha=.22,zorder=0)
ax=axes[1,1]
for cat,lab,col in [('candidate','V 尾反弯双楔',colors['vt']),('alternative','V 尾对称双楔','#535871')]:
    xx,up,down=np.loadtxt(here/cat/'vertical_tail-airfoil.csv',delimiter=',',skiprows=1).T
    ax.plot(xx,100*up,color=col,label=lab)
    ax.plot(xx,100*down,color=col)
    if cat=='candidate':
        ax.plot(xx,50*(up+down),':',color=col,label='反弯翼型中弧线')
ax.axvline(.70,color='#777777',alpha=.6,linestyle=':',label='尾舵铰线')
ax.set(xlabel='x/c',ylabel='翼型纵坐标 / %c',title='尾翼翼型与铰线')
ax.grid(alpha=.2)
ax.legend()
plot_geo.suptitle('V 尾与固定双腹鳍')
for ext in ('png','pdf'):
    plot_geo.savefig(here/f'geometry.{ext}',dpi=180)
plt.close(plot_geo)

r=s.load(here/'results.json')
result,ground,cfd=r['candidate'],r['ground'],r['cfd']
fig,axs=plt.subplots(2,2,figsize=(14,9),layout='constrained')
cases=['rotation','takeoff_oei','M085','M120','M250','cruise','approach','flare','go_around']
labels=['抬轮','单发起飞','Ma 0.85','Ma 1.20','Ma 2.50','巡航','侧风进近','拉平','单发复飞']
sel=[next(row for row in result['stages'] if row['stage']==k and row['cg_case']==('min' if k in cases[-3:] else 'max')) for k in cases]
glabels=['抬轮','拉平','侧风接地','组合敏感点']
x=np.arange(4)
for i,k in enumerate(names):
    axs[0,0].bar(x+(i-2)*.15,[ground[j]['clearance'][k] for j in ('rotate','flare','crosswind','stress')],
                width=.15,label=names[k])
axs[0,0].axhline(0,color='black',lw=.9)
axs[0,0].set(xticks=x,xticklabels=glabels,ylabel='最小地面净空 / m',title='固定腹鳍和全机净空')
axs[0,0].legend(ncols=2,fontsize=9)
sc=result['fuel']['cruise']
xlo,xhi=(x['cg'] for x in sc['physical'])
graphics=axs[0,1]
graphics.axvspan(xlo,xhi,color='#8ac5cc',alpha=.30,label='油箱容量内重心')
for k,label,color in [('without_tail','无尾压力中立点','#888888'),('candidate','装机压力中立点','#16758a')]:
    metric=cfd['naked_metrics'] if k=='without_tail' else cfd['tail_metrics']
    if metric:
        v=metric['x_neutral']
        graphics.axvline(v,color=color,label=label)
        graphics.axvspan(v-.05*s.MAC,v-.03*s.MAC,color=color,alpha=.15,label='对应 3–5% 重心区间')
graphics.scatter([sc['design'][1]['cg']],[.5],color='#b74b24',marker='D',label='保留前箱 3 t 的后界')
graphics.set(xlabel='机身站位 x / m',title='巡航重心后界和 3–5% 静裕度',yticks=[])
graphics.legend(fontsize=8,loc='upper left')
for side,key in [('左','tail_left'),('右','tail_right'),('主翼','elevon_up')]:
    axs[1,0].plot(labels,[row[key] for row in sel],marker='o',label=side)
axs[1,0].axhspan(-25,25,color='#acc5bd',alpha=.18)
axs[1,0].axhline(25,color='#b74b24',ls='--')
axs[1,0].axhline(-25,color='#b74b24',ls='--')
axs[1,0].set(ylabel='要求舵偏 / °',title='初算舵偏，正值为上偏')
axs[1,0].tick_params(axis='x',rotation=28)
axs[1,0].legend()
for variant,name in [('without_tail','无尾'),('candidate','装机零舵'),('tail_up','V 尾舵上偏 8°'),('adjusted','V 尾 −12.5°')]:
    items=[p for p in cfd[variant] if p['stable']]
    if items:
        axs[1,1].plot([p['alpha_deg'] for p in items],[p['cl'] for p in items],marker='o',label=name)
axs[1,1].axhline(cfd['target_cl'],color='#b74b24',ls='--',label='巡航目标 CL')
axs[1,1].set(xlabel='迎角 / °',ylabel='升力系数 CL',title='巡航压力算例')
axs[1,1].legend()
for ext in ('png','pdf'):
    fig.savefig(here/f'results.{ext}',dpi=180)
plt.close(fig)

fig,axes=plt.subplots(1,2,figsize=(13,4.5),layout='constrained')
for key,name,col in [('without_tail','无尾','#777777'),('candidate','V 尾 −16°','#16758a'),
                     ('adjusted','V 尾 −12.5°','#b74b24'),('tail_up','−16° V 尾舵上偏 8°','#7568a2')]:
    items=[v for v in cfd[key] if v['stable']]
    if not items:
        continue
    cl=[v['CL'] for v in items]
    mom=[(v['CMy']*s.CREF+v['CFz']*(cfd['cg']-s.REF))*s.QS*s.S/1e6 for v in items]
    drag=[v['CD']*s.QS*s.S/1000 for v in items]
    for ax,val in zip(axes,[mom,drag]):
        ax.plot(cl,val,marker='o',label=name,color=col)
for ax in axes:
    ax.axvline(cfd['target_cl'],color='#424652',ls='--',alpha=.7,label='目标升力')
    ax.set_xlabel('升力系数 CL')
    ax.grid(alpha=.18)
axes[0].axhline(-.8,color='#424652',ls=':',alpha=.9,label='含推进估计的压力配平值')
axes[0].set(ylabel='重心处压力俯仰力矩 / MN·m',title='相同升力下比较俯仰力矩')
axes[1].set(ylabel='压力阻力 / kN',title='相同升力下比较阻力')
axes[0].legend(fontsize=9)
fig.suptitle('Ma 3.5 巡航压力计算')
for ext in ('png','pdf'):
    fig.savefig(here/f'cruise.{ext}',dpi=180)
plt.close(fig)

