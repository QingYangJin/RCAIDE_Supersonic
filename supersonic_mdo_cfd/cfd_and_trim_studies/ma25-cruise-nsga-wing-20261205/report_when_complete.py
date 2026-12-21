"""Create the user-facing NSGA-II report when the existing run is terminal."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import time
import ctypes

ROOT=Path(__file__).resolve().parent
REPORT=ROOT/'优化完成汇报.md'
WATCH=ROOT/'report-status.json'
COMPLETE='COMPLETED_FIRST_GRID'
STAMP=lambda: datetime.now().astimezone().isoformat(timespec='seconds')
BASE=ROOT.parent/'ma25-low-cruise-wing-20261205'/'screen.json'
VARS=('root_incidence_deg','kink_twist_deg','outboard_twist_deg','tip_twist_deg')

def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def write(path,text):
    tmp=path.with_name(path.name+'.next')
    tmp.write_text(text,encoding='utf-8')
    tmp.replace(path)

def status(state,**fields):
    write(WATCH,json.dumps(dict(state=state,updated=STAMP(),output=REPORT.name,**fields),indent=2,ensure_ascii=False))

def fmt_angles(row,keys):
    return ' / '.join(f'{row[k]:+.3f}°' for k in keys)

def finish(cur,cfg,rows,pareto,base):
    if cur.get('state')!=COMPLETE:
        return ('# Ma25 巡航翼角优化运行中止\n\n'
            f'记录时间：{STAMP()}。本轮状态：{cur["state"]}。已记录 **{len(rows)}** 个独立方案，'
            f'主管进程最后记录到第 **{cur.get("generation","?")} / {cfg["generations"]}** 代。\n\n'
            f'原因：{cur.get("error") or "主管进程退出，未写入正常完成状态。"}\n\n'
            '已有数据保存在算例目录和 evaluations.csv，可用检查点继续运行。当前结果为中途记录。\n')
    feasible=[r for r in rows if r.get('status')=='FEASIBLE_CFD' and max(r['G'])<=1e-9]
    if len(rows)!=cur.get('unique_completed') or {r['tag'] for r in pareto}-{r['tag'] for r in feasible}:
        raise RuntimeError('Completion receipt, case data and Pareto rows disagree')
    counts=Counter(r['status'] for r in rows)
    lines=['# Ma25 巡航翼角 NSGA-II 完成汇报','',
           f'写入时间：{STAMP()}。首套网格搜索完成 **{cur["generation"]} 代**，'
           f'共计算或判定 **{len(rows)}** 个独立方案；其中 **{len(feasible)}** 个通过几何、升力、迎角和求解约束，'
           f'**{len(pareto)}** 个进入首套网格的 Pareto 前沿。','',
           f'巡航条件：Mach {cfg["mach"]:.1f}、{cfg["h_km"]:.2f} km、{cfg["mass_t"]:.3f} t，'
           f'平飞目标 CL = {cfg["target_cl"]:.6f}，机身迎角上限 {cfg["alpha_limit_deg"]:.2f}°。'
           f'在 5° 处升力未达到要求：{counts["LIFT_LIMIT"]}；'
           f'几何约束超限：{counts["GEOMETRY_LIMIT"]}；数值状态未确定：{counts["NOT_COMPUTABLE"]}。','']
    if not feasible:
        lines+=['本轮没有通过全部硬约束的候选。数值失败不计为气动不可行。']
    else:
        pick=[
          ('最接近 4.50°',min(feasible,key=lambda r:(abs(r['alpha_deg']-4.5),abs(r['moment_at_55p20_MNm']),r['drag_kN']))),
          ('阻力最低',min(feasible,key=lambda r:(r['drag_kN'],abs(r['moment_at_55p20_MNm'])))),
          ('55.20 m 配平残差最小',min(feasible,key=lambda r:(abs(r['moment_at_55p20_MNm']),r['drag_kN']))),
          ('最接近静裕度目标',min(feasible,key=lambda r:(r['F'][2],r['drag_kN']))),
        ]
        over=[r for r in feasible if r['zero_trim_in_fuel_envelope']]
        exact=[r for r in over if 3<=100*(r['neutral_point_m']-r['zero_trim_cg_m'])/34.79946436537119<=5]
        if exact:
            pick.append(('同时满足油箱包线零舵配平及静裕度',min(exact,key=lambda r:r['drag_kN'])))
        elif over:
            pick.append(('现有油箱内可零舵配平、阻力最低',min(over,key=lambda r:r['drag_kN'])))
        grouped={}
        for reason,r in pick:
            x=grouped.setdefault(r['tag'],[[],r])
            x[0].append(reason)
        lines+=['| 选型理由 | 方案 | 翼根安装角／三个相对扭转角 | 等升力迎角 | 阻力估值 | 55.20 m 俯仰残差 | 零舵配平重心 | 零舵配平时静裕度 |',
                '|---|---|---|---:|---:|---:|---:|---:|']
        for reasons,r in grouped.values():
            aft='（包线外）' if not r['zero_trim_in_fuel_envelope'] else ''
            sm=100*(r['neutral_point_m']-r['zero_trim_cg_m'])/34.79946436537119
            lines+=[f'| {"、".join(reasons)} | {r["tag"]} | {fmt_angles(r,VARS)} | {r["alpha_deg"]:.3f}° | '
                    f'{r["drag_kN"]:.1f} kN | {r["moment_at_55p20_MNm"]:+.3f} MN·m | '
                    f'{r["zero_trim_cg_m"]:.3f} m{aft} | {sm:.2f}% MAC |']
        lines+=['',f'可行方案中，**{len(over)}** 个可在现有油箱重心包线内零舵配平，'
                f'其中 **{len(exact)}** 个在该配平重心满足 3–5% MAC。']
        ref=next((r for r in base['rows'] if r['tag']=='base-check'),None)
        if ref:
            rr=pick[1][1]
            lines+=['',f'作为对照，上一轮全翼 +3° 基准在同类网格上的等升力迎角 '
                    f'{ref["operating_alpha_deg"]:.3f}°、阻力 {ref["total_drag_kN"]:.1f} kN。'
                    f'本轮最低阻力方案相对该对照变化 {rr["drag_kN"]-ref["total_drag_kN"]:+.1f} kN。'
                    '这是首套网格的零舵比较，需独立网格复核。']
        lines+=['','配平残差采用 +0.80 MN·m 的推进俯仰力矩假定；阻力为压力加估算摩擦。'
                '静裕度按局部定舵斜率求得，最终选型需复核网格和舵偏配平。']
    lines+=['','完整数据：evaluations.csv；首套网格前沿：pareto-first-grid.csv。','']
    return '\n'.join(lines)

def process_live(pid):
    k=ctypes.WinDLL('kernel32')
    k.OpenProcess.argtypes=(ctypes.c_uint,ctypes.c_int,ctypes.c_uint)
    k.OpenProcess.restype=ctypes.c_void_p
    k.WaitForSingleObject.argtypes=(ctypes.c_void_p,ctypes.c_uint)
    k.WaitForSingleObject.restype=ctypes.c_uint
    k.CloseHandle.argtypes=(ctypes.c_void_p,)
    p=k.OpenProcess(0x00100000,False,pid)
    if not p:
        return False
    try:
        return k.WaitForSingleObject(p,0)==258
    finally:
        k.CloseHandle(p)

def inputs(cur):
    cfg=read(ROOT/'run-config.json')
    rows=[read(path) for path in (ROOT/'cases').glob('*/evaluation.json')]
    front=ROOT/'pareto-first-grid.json'
    return cfg,rows,read(front) if front.is_file() else [],read(BASE)

def watch():
    while True:
        cur=read(ROOT/'status.json')
        if cur['state']==COMPLETE or cur['state']=='FAILED' or not process_live(cur['pid']):
            cur=read(ROOT/'status.json')
            if cur['state']!=COMPLETE and cur['state']!='FAILED' and process_live(cur['pid']):
                continue
            if cur['state']=='RUNNING':
                cur=dict(cur,state='PROCESS_EXITED')
            write(REPORT,finish(cur,*inputs(cur)))
            status('REPORT_WRITTEN',optimization_state=cur['state'],generation=cur['generation'])
            return
        status('WATCHING',optimization_pid=cur['pid'],generation=cur['generation'])
        time.sleep(18)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--check',action='store_true')
    args=p.parse_args()
    if args.check:
        cur=read(ROOT/'status.json')
        assert process_live(cur['pid'])
        cfg,rows,pf,base=inputs(cur)
        assert '未写入正常完成状态' in finish(dict(cur,state='PROCESS_EXITED'),cfg,rows,pf,base)
        assert '没有通过全部硬约束' in finish(dict(cur,state=COMPLETE,unique_completed=len(rows)),cfg,rows,pf,base)
        print('Live optimization endpoint confirmed and terminal report branches render.')
    else:
        try:
            watch()
        except Exception as exc:
            status('REPORT_ERROR',error=f'{type(exc).__name__}: {exc}')
            raise
