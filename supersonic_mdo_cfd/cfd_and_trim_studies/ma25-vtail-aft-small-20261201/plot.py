"""Compare the installed V-tail outlines and effective tail volumes."""
from pathlib import Path
import json
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.collections import PolyCollection
from analyse import ROOT, OLD, read_csv

font_manager.fontManager.addfont(r'C:\Windows\Fonts\simhei.ttf')
plt.rcParams.update({'font.family':['SimHei','DejaVu Sans'],'font.size':11,'axes.unicode_minus':False,
                     'axes.spines.top':False,'axes.spines.right':False})
names=('area-271-aft-0','area-165-aft-5','area-135-aft-5')
labels=('原 V 尾 271 m²','165 m² 后移 5 m','135 m² 后移 5 m')
shades=('#70849d','#188173','#b16842')
views=[]
for folder in names:
    with np.load(ROOT/folder/'tagged-source-surface.npz') as data:
        tri=data['points'][data['triangles']]
        reg=data['regions']
        tail=np.char.startswith(reg,'vertical_tail')
        fins=np.char.startswith(reg,'ventral_fin')
        views.append((tri[tail],tri[fins],tri[~(tail|fins)]))
fig,axes=plt.subplots(2,2,figsize=(12,7.6),layout='constrained')
for ax,uu,vv,title,xlab,ylab in [(axes[0,0],0,2,'后机身侧视','机身站位 x / m','高度 z / m'),
                               (axes[0,1],1,2,'后视','横向位置 y / m','高度 z / m')]:
    t,f,b=views[0]
    for arr,col,op in [(b,'#bfc7d2',.14),(f,'#515466',.75)]:
        chosen=arr[arr[:,:,0].max(axis=1)>=70]
        ax.add_collection(PolyCollection(chosen[:,:,[uu,vv]],facecolors=col,edgecolors='none',alpha=op,rasterized=True))
    for (t,_,_),name,col in zip(views,labels,shades):
        ax.add_collection(PolyCollection(t[:,:,[uu,vv]],facecolors=col,edgecolors='none',alpha=.12,rasterized=True))
        ax.scatter(t[::8,:,uu].ravel(),t[::8,:,vv].ravel(),s=.2,color=col,alpha=.25,label=name)
    ax.set(xlabel=xlab,ylabel=ylab,title=title,xlim=(71,91) if uu==0 else (-16,16),ylim=(-5,12))
    ax.set_aspect('equal',adjustable='box')
    ax.grid(alpha=.2)
    ax.legend(loc='upper right',fontsize=9,markerscale=8)
rows=read_csv(ROOT/'geometry-sweep.csv')
pitch=read_csv(ROOT/'pitch-sizing.csv')
for area,name,col in zip(('270.7788','165.0','135.0'),labels,shades):
    select=[r for r in rows if r['area_m2']==area]
    x=[float(r['dx']) for r in select]
    axes[1,0].plot(x,[float(r['vh']) for r in select],marker='o',label=name,color=col)
    axes[1,1].plot(x,[float(next(p['downforce_kn'] for p in pitch if p['case']==r['case'])) for r in select],
                   marker='o',label=name,color=col)
for ax,yt,title in [(axes[1,0],'纵向尾容量','缩面积对尾容量的影响'),
                    (axes[1,1],'所需 V 尾下压力 / kN','巡航等升力、等力矩一阶估算')]:
    ax.set(xticks=range(6),xlabel='V 尾名义根部前缘后移量 / m',ylabel=yt,title=title)
    ax.grid(alpha=.25)
axes[1,1].legend()
fig.savefig(ROOT/'tail-comparison.png',dpi=170)
fig.savefig(ROOT/'tail-comparison.pdf',dpi=150)
