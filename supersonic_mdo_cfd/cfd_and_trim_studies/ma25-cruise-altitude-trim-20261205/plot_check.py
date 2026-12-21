from pathlib import Path
import json
import matplotlib
matplotlib.use('Agg')
from matplotlib import font_manager, pyplot as plt
font_manager.fontManager.addfont(r'C:\Windows\Fonts\simhei.ttf')
plt.rcParams.update({'font.family':['SimHei','DejaVu Sans'],'axes.unicode_minus':False,'axes.spines.top':False,'axes.spines.right':False})
a,b=[json.loads(Path(n).read_text()) for n in ('results.json','verification-results.json')]
fig, axes=plt.subplots(1,2,figsize=(10,4.3),layout='constrained')
for item,label,style in ((a,'主网格','o-'),(b,'独立重划网格','s-')):
 r=item['fixed_5deg_by_deflection']
 dx=[p['tail_te_up_deg'] for p in r]
 axes[0].plot(dx,[p['pitch_residual_MNm'] for p in r],style,label=label)
 axes[1].plot(dx,[p['h_km'] for p in r],style,label=label)
d=a.get('direct_five_deg_3p7_test')
if d:
 axes[0].scatter([d['tail_te_up_deg']],[d['pitch_residual_MNm']],marker='D',color='#b54b32',zorder=10,label='3.7° 带舵直接算例')
 axes[1].scatter([d['tail_te_up_deg']],[d['h_km']],marker='D',color='#b54b32',zorder=10)
axes[0].axhline(0,color='#5f6571',lw=.8)
for q in axes:
 q.set_xlabel('V 尾同向舵偏 / °（上偏为正）')
 q.grid(alpha=.18)
axes[0].set_ylabel('总俯仰力矩残差 / MN·m（抬头为正）')
axes[1].set_ylabel('满足气动升力等于重量时的高度 / km')
axes[0].legend(frameon=False,loc='best')
fig.suptitle('机身迎角固定 5°：升力所需高度与俯仰配平残差')
fig.savefig('five-degree-comparison.png',dpi=175)
fig.savefig('five-degree-comparison.pdf')
