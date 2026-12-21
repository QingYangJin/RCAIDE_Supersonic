"""Make an engineering review sheet for the completed direct cases."""
import matplotlib
matplotlib.use('Agg')
from matplotlib import font_manager, pyplot as plt
import numpy as np
from reduce_screen import CG0, HERE, LABELS, MAC, reduce

for f in (r'C:\Windows\Fonts\simhei.ttf',r'C:\Windows\Fonts\msyh.ttc'):
    try:
        font_manager.fontManager.addfont(f)
    except FileNotFoundError:
        pass
plt.rcParams.update({'font.family':['SimHei','Microsoft YaHei','DejaVu Sans'],
                     'axes.unicode_minus':False,'axes.spines.right':False,'axes.spines.top':False,
                     'font.size':11,'pdf.fonttype':42})
COLORS = {'main-zero':'#587186','check-zero':'#587186','fixed-inc17':'#006d70',
          'check-inc17':'#006d70','fixed-inc18':'#a9652f','check-inc18':'#a9652f','check-up5':'#87547d','check-down5':'#87547d'}

def draw(primary,primary_angle):
    candidates,polar=reduce()
    chosen=next((r for r in polar if r['tag']==primary and r['alpha_deg']==primary_angle and 'neutral_m' in r),None)
    if not chosen:
        return
    fig,axes=plt.subplots(2,2,figsize=(13.7,8),layout='constrained')
    a,b,c,d=axes.flat
    show=('main-zero','check-zero','fixed-inc17','check-inc17','fixed-inc18','check-inc18','check-up5','check-down5')
    keyed={r['tag']:r for r in candidates}
    for i,k in enumerate(k for k in show if k in keyed):
        r=keyed[k]
        a.plot(r['equal_lift_height_km'],i,'o',color=COLORS[k],ms=7,mfc='white' if k.startswith('check-') else COLORS[k])
        a.text(r['equal_lift_height_km']+.023,i,f"{r['equal_lift_height_km']:.2f}",va='center',color=COLORS[k])
    a.set_yticks(range(len(keyed)),[LABELS.get(k,k) for k in show if k in keyed])
    a.invert_yaxis()
    a.set_xlabel('4.5° 等升力高度 / km')
    a.set_xlim(min(r['equal_lift_height_km'] for r in candidates)-.14,
               max(r['equal_lift_height_km'] for r in candidates)+.22)

    cg_lo=min(CG0-.75,min(r['trim_cg_m'] for r in candidates)-.1)
    xs=np.linspace(cg_lo,max(CG0+.35,max(r['trim_cg_m'] for r in candidates)+.12))
    b.axhline(0,color='#8a8e95',lw=1)
    b.axvline(CG0,color='#8a8e95',ls=':',label=f'原重心 / 巡航油量约束后限 {CG0:.3f} m')
    b.axvspan(CG0,xs[-1],color='#8a8e95',alpha=.1)
    for k in ('main-zero','check-zero','fixed-inc17','check-inc17','fixed-inc18','check-inc18'):
        if k not in keyed:
            continue
        r=keyed[k]
        ys=(xs-r['trim_cg_m'])*r['normal_force_kN']/1000
        b.plot(xs,ys,'--' if k.startswith('check-') else '-',color=COLORS[k],label=LABELS[k])
        if r['trim_cg_within_fuel_bounds']:
            b.plot(r['trim_cg_m'],0,'o',color=COLORS[k],ms=5,mfc='white' if k.startswith('check-') else COLORS[k])
    b.set_xlabel('巡航重心站位 / m')
    b.set_ylabel('总俯仰力矩 / MN·m（抬头为正）')
    b.legend(frameon=False,fontsize=8,ncol=2,loc='upper left')

    for k in ('main-zero','check-zero','fixed-inc17','check-inc17','fixed-inc18','check-inc18'):
        sub=sorted((r for r in polar if r['tag']==k),key=lambda r:r['alpha_deg'])
        if sub:
            c.plot([r['alpha_deg'] for r in sub],[r['equal_lift_height_km'] for r in sub],
                   'o--' if k.startswith('check-') else 'o-',color=COLORS[k],label=LABELS[k],
                   mfc='white' if k.startswith('check-') else COLORS[k])
    c.set_xlabel('机身迎角 / °')
    c.set_ylabel('等升力高度 / km')
    c.set_xticks([4.3,4.5,4.7])
    c.legend(frameon=False,fontsize=9)

    r=chosen
    d.axvspan(r['required_neutral_min_at_trim_m'],r['required_neutral_max_at_trim_m'],color='#c48d40',alpha=.22)
    d.axhline(.50,color='#c9cfd2',lw=2)
    d.plot(r['trim_cg_m'],.50,'o',color='#006d70',ms=9)
    d.plot(r['neutral_m'],.50,'D',color='#006d70',ms=7)
    d.annotate(f"配平重心\n{r['trim_cg_m']:.2f} m",(r['trim_cg_m'],.50),xytext=(0,-22),
               textcoords='offset points',ha='center',va='top')
    d.annotate(f"定舵中立点\n{r['neutral_m']:.2f} m",(r['neutral_m'],.50),xytext=(0,-22),
               textcoords='offset points',ha='center',va='top')
    d.text((r['required_neutral_min_at_trim_m']+r['required_neutral_max_at_trim_m'])/2,.68,
           '3–5% MAC\n所需中立点窗口',ha='center',va='bottom',color='#7d5527')
    d.set_yticks([])
    d.set_ylim(.05,1)
    d.set_xlim(r['trim_cg_m']-.8,r['neutral_m']+.8)
    d.set_xlabel('距机头基准站位 / m')
    d.set_title(f"{LABELS[primary]} / {primary_angle:.2f}°：定舵静裕度 {r['margin_at_trim_pct']:.1f}% MAC",fontsize=11,loc='left')
    for ax in (a,b,c):
        ax.grid(alpha=.18)
    fig.suptitle('Ma25｜Mach 3.5、354.14 t：4.3–4.7° 直算与纵向配平',fontweight='bold',fontsize=17)
    fig.savefig(HERE/'cruise-4p5-screen.png',dpi=175)
    fig.savefig(HERE/'cruise-4p5-screen.pdf')

if __name__=='__main__':
    import sys
    draw(sys.argv[1] if len(sys.argv)>1 else 'main-zero',float(sys.argv[2]) if len(sys.argv)>2 else 4.3)
