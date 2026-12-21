"""Plot only completed, numerically screened points."""
import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager, pyplot as plt
import numpy as np
from scipy.interpolate import PchipInterpolator
from reduce_wing import HERE,H,TARGET,labels,reduce
font_manager.fontManager.addfont(r'C:\Windows\Fonts\simhei.ttf')
plt.rcParams.update({'font.family':['SimHei','DejaVu Sans'],'axes.unicode_minus':False,
                     'axes.spines.top':False,'axes.spines.right':False,'font.size':10,'pdf.fonttype':42})
def draw():
    rows,_,_=reduce()
    fig,axes=plt.subplots(2,2,figsize=(12.4,7.4),layout='constrained')
    a,b,c,d=axes.flat
    colors={'base-main':'#596975','base-check':'#596975','outboard':'#007477',
            'graded':'#2f5984','uniform275':'#755582','root275':'#a35b2a','check-root275':'#a35b2a'}
    y=np.arange(len(rows))
    for j,r in enumerate(rows):
        tag=r['tag']
        color=colors.get(tag,'#44545c')
        if not tag.startswith('check-') and tag!='base-main':
            stations=[4.65,10.5,24.98012825394132,26.98012825394132]
            x=np.linspace(stations[0],stations[-1],180)
            inc=[r['root_deg'],r['kink_deg'],r['tip_deg'],r['tip_deg']]
            a.plot(x,PchipInterpolator(stations,inc)(x),color=color,
                   label=('基准' if tag=='base-check' else labels[tag]),lw=1.4,alpha=.9)
            a.plot(stations,inc,ls='none',marker='o',color=color,ms=3.5)
        point = dict(marker='D' if tag.startswith('check-') else 'o', color=color, ms=6,ls='none',
                     markerfacecolor='white' if tag.startswith('check-') else color)
        b.plot(r['operating_alpha_deg'],j,**point)
        c.plot(r.get('paired_delta_drag',0.),j,**point)
        d.plot(r['static_margin_at_55p20_pct'],j,**point)
    a.set_xticks([4.65,10.5,24.98],['翼根｜4.65','折点｜10.50','外翼｜24.98'])
    a.set_xlabel('半展向站位 / m')
    a.set_ylabel('局部安装角 / °')
    a.axhline(3,color='#727579',lw=.8,ls='--',alpha=.75)
    a.legend(frameon=False,ncol=2,fontsize=8,loc='lower left')
    b.set_xlabel('等升力时机身迎角 / °')
    b.axvline(4.5,color='#727579',lw=.85,ls='--')
    c.set_xlabel('等升力阻力相对同类网格基准的变化 / kN')
    c.axvline(0,color='#727579',lw=.85,ls='--')
    d.set_xlabel('重心 55.20 m 的定舵静稳定裕度 / % MAC')
    d.axvspan(3,5,color='#b47a38',alpha=.2,label='静裕度目标')
    d.legend(frameon=False,fontsize=8,loc='lower left')
    for ax in (b,c,d):
        ax.set_yticks(y,[labels[r['tag']] for r in rows])
        ax.set_ylim((len(y)-.4,-.6))
    for ax in axes.flat:
        ax.grid(alpha=.19)
        ax.set_axisbelow(True)
    fig.suptitle(f'Ma25 巡航翼角筛选｜Mach 3.5，{H:.2f} km，等升力 $C_L={TARGET:.4f}$',fontsize=15)
    fig.savefig(HERE/'wing-angle-cruise.png',dpi=170)
    fig.savefig(HERE/'wing-angle-cruise.pdf')
if __name__=='__main__':
    draw()
