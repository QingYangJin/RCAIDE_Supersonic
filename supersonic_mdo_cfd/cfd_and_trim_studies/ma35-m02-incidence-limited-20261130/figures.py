"""Export directly solved aero data, comparison plots and representative geometry."""
import json
import math
import os
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
import matplotlib.pyplot as plt
import numpy as np

from search import (ALPHA, LOW_A, CUTOFF_HEAVY, CUTOFF_NOMINAL, FIELDS, OBJECTIVES,
                    direct_table, old_cruise, objective_means, valid_cases, write_csv)
from study import HERE, FORE, OLD, ZERO, SOURCE, exp, geom, root

FONT = Path("C:/Windows/Fonts/msyh.ttc")
font_manager.fontManager.addfont(FONT)
plt.rcParams.update({"font.family": font_manager.FontProperties(fname=FONT).get_name(),
                     "axes.unicode_minus": False})
COLORS = ["#bb5a43", "#535f75", "#1b7b95", "#469461", "#7551a5", "#c17a26"]
KEYS = ("cl", "cd_p", "ld_p", "cm")


def name(point):
    f, i, t1, t2 = point
    if point == (FORE,*OLD):
        return "旧基准（超限）"
    if not any(point):
        return "原始零角度对照"
    return f"翼根 {i:+g}°，扭转 {t1:+g}° / {t2:+g}°"


def finite(record, key):
    return float(record[key]) if key in record else math.nan


def collect(level):
    valid = {}
    if level == "coarse":
        for x,r in old_cruise():
            if x in ((0.,*ZERO),(FORE,*OLD)) and 3 <= float(r["alpha_deg"]) <= 5:
                valid[x,3.5,float(r["alpha_deg"])] = r
    for x,r in valid_cases(level):
        valid[x,r["mach"],r["alpha_deg"]] = r
    return valid


def direct_polar():
    rows = []
    for level in ("coarse","screen"):
        polar = collect(level)
        for (x,m,a),r in sorted(polar.items()):
            rows.append(dict(zip(FIELDS,x)) | {"mesh":level, "mach":m, "alpha_deg":a}
                        | {key:finite(r,key) for key in KEYS})
    write_csv(HERE/"cfd-polars.csv", rows)
    return rows


def polars(points, predictions, direct):
    panels = [(3.5,"ld_p","Ma 3.5 巡航升阻比（仅压力阻力）"),
              (3.5,"cl","Ma 3.5 巡航升力系数"),
              (3.5,"cd_p","Ma 3.5 巡航压力阻力系数"),
              (.2,"cl","Ma 0.2 低速升力系数")]
    fig, axs = plt.subplots(2,2,figsize=(12,8),layout="constrained")
    for ax,(mach,key,title) in zip(axs.flat,panels):
        ax.set(title=title,xlabel="机体迎角 α（°）",ylabel={"ld_p":r"$L/D_p$","cl":r"$C_L$","cd_p":r"$C_{D,p}$"}[key])
        ax.grid(alpha=.22)
        if mach == 3.5 and key == "cl":
            for cl in [CUTOFF_NOMINAL, CUTOFF_HEAVY]:
                ax.axhline(cl,c="#a5a7ad",ls=":",lw=.9)
        for x,c in zip(points,COLORS):
            series = sorted((a,finite(row,key)) for (p,m,a),row in direct.items() if p==x and m==mach)
            if x in predictions:
                p = predictions[x]
                data = np.asarray(p["high"])
                y = p["low"] if mach == .2 else {"cl":data[:,0],"cd_p":data[:,1],"ld_p":data[:,0]/data[:,1]}[key]
                ax.plot(LOW_A if mach==.2 else ALPHA,y,"--", color=c,lw=1.25,
                        label=(name(x)+"（预测）") if not series else None)
            if series:
                a,y = zip(*series)
                ax.plot(a,y,"o-",color=c,label=name(x),ms=4)
        handles,labels=ax.get_legend_handles_labels()
        if labels:
            ax.legend(frameon=False,fontsize=8)
    fig.savefig(HERE/"aero-polars.png",dpi=175)
    plt.close(fig)


def plot_pareto(info,points,direct_rows):
    from search import load_csv
    data = load_csv(HERE/"predicted-pareto.csv")
    x = [float(r[OBJECTIVES[1]]) for r in data]
    y = [float(r[OBJECTIVES[0]]) for r in data]
    z = [float(r[OBJECTIVES[2]]) for r in data]
    fig,ax=plt.subplots(figsize=(7.4,5.3),layout="constrained")
    cloud=ax.scatter(x,y,c=z,cmap="viridis",s=10,alpha=.8,label="代理模型")
    fig.colorbar(cloud,ax=ax,label=r"Ma 0.2 区间平均 $C_L$")
    for r in direct_rows:
        ax.plot(r[OBJECTIVES[1]],r[OBJECTIVES[0]],"s",ms=6,
                markerfacecolor="white",markeredgecolor="#26384a")
    if direct_rows:
        ax.plot([],[],"s",ms=6,markerfacecolor="white",markeredgecolor="#26384a",label="同口径整机 CFD")
    for label,r in info["candidates"].items():
        yy,xx,_=r["objectives"]
        if label == "balanced":
            ax.annotate("折中点",(xx,yy),xytext=(8,-16),textcoords="offset points",fontsize=9)
    ax.set(xlabel=r"Ma 3.5 区间平均 $C_L$",ylabel=r"Ma 3.5 区间平均 $L/D_p$",title="主翼安装角与扭转的三目标取舍")
    ax.grid(alpha=.22)
    ax.legend(frameon=False)
    fig.savefig(HERE/"pareto.png",dpi=175)
    plt.close(fig)


def geometry(x):
    import plotly.graph_objects as go
    import pyvista as pv
    from scipy.spatial import cKDTree
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    folder=root(x[1:],x[0])
    if not (folder/"tagged-source-surface.npz").exists():
        if geom.build_design(*x)["status"] != "passed":
            return None
    with np.load(folder/"tagged-source-surface.npz") as rec:
        points, faces, tags = [rec[key] for key in ("points","triangles","regions")]
    mesh = pv.PolyData(points, np.column_stack([np.full(len(faces),3),faces]).ravel())
    sm = mesh.decimate(.95,volume_preservation=True)
    xy = np.asarray(sm.points)
    f = sm.faces.reshape(-1,4)[:,1:]
    classif=tags[cKDTree(points[faces].mean(axis=1)).query(xy[f].mean(axis=1))[1]]
    color=np.full(len(f),"#8196a6",dtype="U7")
    color[np.isin(classif,("main_wing","wing_tip","wing_trailing_edge"))]="#286783"
    color[np.isin(classif,("forebody_upper","forebody_lower"))]="#ac684e"
    color[np.isin(classif,("wing_body_fairing","fairing_trailing_edge"))]="#b2a58c"
    fig=go.Figure(go.Mesh3d(x=xy[:,0],y=xy[:,1],z=xy[:,2],i=f[:,0],j=f[:,1],k=f[:,2],
                            facecolor=color,flatshading=False))
    fig.update_layout(title=name(x),scene=dict(aspectmode="data",
        xaxis_title="x（m）",yaxis_title="y（m）",zaxis_title="z（m）",
        camera=dict(eye=dict(x=-1.5,y=2.2,z=1.0),projection=dict(type="orthographic"))),
        margin=dict(l=0,r=0,t=56,b=0))
    fig.write_html(HERE/"geometry-3d.html",include_plotlyjs=True)
    fig=plt.figure(figsize=(10,6),layout="constrained")
    ax=fig.add_subplot(projection="3d")
    ax.add_collection3d(Poly3DCollection(xy[f],facecolors=color,linewidths=0))
    ax.set(xlim=(0,95),ylim=(-28,28),zlim=(-10,10),xlabel="x（m）",ylabel="y（m）",zlabel="z（m）",
           title=name(x))
    ax.set_box_aspect((95,56,20))
    ax.view_init(elev=22,azim=-125)
    fig.savefig(HERE/"geometry.png",dpi=175)
    plt.close(fig)
    return folder


def main():
    direct_polar()
    summary=HERE/"search-summary.json"
    if not summary.is_file():
        print("Awaiting the surrogate search")
        return
    info=json.loads(summary.read_text())
    pred={tuple(r["design"]):r for r in info["candidates"].values()}
    dr=direct_table("coarse")
    selected=[(FORE,*OLD),(FORE,*ZERO)]
    for k in ("balanced","max_cruise_ld_p","max_cruise_cl","max_low_cl"):
        x=tuple(info["candidates"][k]["design"])
        if x not in selected:
            selected.append(x)
    polars(selected,pred,collect("coarse"))
    plot_pareto(info,selected,dr)
    if len(sys.argv)>1:
        geometry(tuple(info["candidates"]["balanced"]["design"]))

if __name__=="__main__":
    main()

