"""Plot the direct CFD branches against the lift requirement."""
from plot_wing import plt
from reduce_wing import HERE,H,Q,S,CF,TARGET,labels,eval_at,reduce
qS=Q*S
sty={'base-main':('#485862','-'),'base-check':('#485862','--'),'outboard':('#007477','-'),
     'graded':('#2f5984','-'),'uniform275':('#755582','-'),
     'root275':('#a35b2a','-'),'check-root275':('#a35b2a','--')}
def draw():
    eq,_,raw=reduce()
    fig,ax=plt.subplots(1,3,figsize=(13.8,4.2),layout='constrained')
    keys=('cl','total_drag_kN','pitch_at_55p20_MNm')
    for t, (col, ls) in sty.items():
        rr=[p for p in raw if p['tag']==t]
        if not rr:
            continue
        rs=[eval_at(t,p['wet_m2'],p['cl'],p['cd_p'],p['cm'],p['cfz'],p['alpha_deg'],0) for p in rr]
        op=next((v for v in eq if v['tag']==t),None)
        for j,k in enumerate(keys):
            ax[j].plot([p['operating_alpha_deg'] for p in rs],[p[k] for p in rs],
                     color=col,ls=ls,marker='o',ms=3,lw=1.05,label=labels[t])
            if op:
                ax[j].plot(op['operating_alpha_deg'],op[k],color=col,marker='o',
                          markerfacecolor='white',mew=1.15,ms=5,ls='none')
    ax[0].set_ylabel('气动升力系数')
    ax[0].axhline(TARGET,color='#666',ls=':',lw=1)
    ax[1].set_ylabel('压力＋估算摩擦阻力 / kN')
    ax[2].set_ylabel('俯仰残余力矩 / MN·m')
    ax[2].axhline(0.,color='#666',ls=':',lw=1)
    for a in ax:
        a.axvline(4.5,color='#666',ls=':',lw=.9)
        a.set_xlabel('机身迎角 / °')
        a.grid(alpha=.2)
    ax[0].legend(ncol=2,frameon=False,fontsize=7.5,loc='upper left')
    fig.suptitle(f'Mach 3.5，{H:.2f} km｜实心：CFD 算点；空心：等升力点；力矩绕重心 55.20 m',fontsize=12)
    fig.savefig(HERE/'wing-angle-polars.png',dpi=170)
    fig.savefig(HERE/'wing-angle-polars.pdf')
if __name__=='__main__':
    draw()
