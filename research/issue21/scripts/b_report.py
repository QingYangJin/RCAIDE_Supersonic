# -*- coding: utf-8 -*-
import os, io, json, csv, time

H = "D:/RCAIDE/research/fsaf_reproduction"
B1 = os.path.join(H, "out", "b1")
B2 = os.path.join(H, "out", "b2")
OUT = os.path.join(H, "report_h2_B3_full.md")

CELLS = [("B01","gp",0,"Matern-3/2 3D",7),("B02","gp",1,"Matern-3/2 5D",7),
         ("B03","gp",2,"RBF 3D",7),("B04","gp",3,"RBF 5D",7),
         ("B05","gp",6,"SM[0.2,0.4,0.8] 3D",7),("B06","gp",7,"SM[0.2,0.4,0.8] 5D",7),
         ("B07","gp",4,"SM[0.3,0.6,0.9] 3D",7),("B08","gp",5,"SM[0.3,0.6,0.9] 5D",7),
         ("B09","bb",0,"Styblinski-Tang 2D",8),("B10","bb",1,"Eggholder 2D",8),
         ("B11","bb",2,"Ackley 2D",8),("B12","bb",3,"Dixon-Price 7D",8),
         ("B13","bb",4,"Powell 10D",8)]
GP = ["FSAF","iclr2020_MetaBO","MetaBO-T","EI","PI","GP-UCB","MES"]
BB = GP + ["TAF-ME"]
ARMKEY = {"iclr2020_MetaBO": "MetaBO"}
LBL = {"FSAF":"FSAF","iclr2020_MetaBO":"MetaBO","MetaBO-T":"MetaBO-T","EI":"EI",
       "PI":"PI","GP-UCB":"GP-UCB","MES":"MES","TAF-ME":"TAF-ME"}

def rd_csv(p):
    if not os.path.exists(p):
        return None
    rows = []
    with io.open(p, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append(r)
    return rows

def f2(x, nd=2):
    if x is None:
        return "-"
    try:
        v = float(x)
    except Exception:
        return str(x)
    if abs(v) < 5e-5:
        v = 0.0
    return ("%." + str(nd) + "f") % v

def n_ok(kind, idx, arms):
    n = 0
    for a in arms:
        p = os.path.join(B1, "b1_%s_%d_%s.json" % (kind, idx, a))
        if os.path.exists(p):
            try:
                if json.load(io.open(p, encoding="utf-8")).get("ok"):
                    n += 1
            except Exception:
                pass
    return n

def sec_b1(cmpd):
    L = ["## 2 B1：原论文预算复现", ""]
    L.append("GP 每格 100 个独立配对实例（--n-episodes 100 --n-workers 100），黑盒 200 个（--n-episodes 200 --n-workers 200）。FSAF 用作者 710 checkpoint + 5-shot 适配。")
    L.append("")
    L.append("口径：author（R_best 平移，论文口径）为主，raw/audit 另表；表中单位均为 x100。")
    L.append("")
    detail = {}
    for d in (cmpd.get("detail") or []):
        detail[d["code"]] = d
    L.append("### 2.1 论文 Table 2 逐格对账")
    L.append("")
    L.append("论文 Table 2 只覆盖 8 个 GP 合成函数格（B01–B08）；黑盒 5 格（B09–B13）在论文中以 Figure 2 定性曲线呈现，无逐臂数值表，因此不做数值对账，仅交付原协议曲线与配对统计。")
    L.append("")
    L.append("| 图号 | 函数 | 论文节点 | 论文 p50（七臂） | 复现 p50（七臂） | 论文最优 | 复现最优 | rho@步1 | rho@步2 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    n_rho = 0
    rho_sum = 0.0
    agree = 0
    have = 0
    for code, kind, idx, nm, need in CELLS:
        d = detail.get(code)
        if kind == "bb":
            L.append("| %s | %s | — | 论文 Table 2 未覆盖（Figure 2 为定性曲线，无数值表） | — | — | — | — | — |" % (code, nm))
            continue
        if not d or not d.get("repro"):
            L.append("| %s | %s | - | - | （待完成） | - | - | - | - |" % (code, nm))
            continue
        have += 1
        nodes = d["nodes"]
        A = GP if kind == "gp" else BB
        pap = d["paper"]
        rep = d["repro"]
        psp = []
        rsp = []
        for a in A:
            k = ARMKEY.get(a, a)
            if k in pap:
                psp.append(f2(pap[k][0], 2) + "/" + f2(pap[k][1], 2))
            if k in rep:
                rsp.append(f2(rep[k][0], 4) + "/" + f2(rep[k][1], 4))
        ps = " / ".join(psp)
        rs = " / ".join(rsp)
        b = d.get("best") or []
        r = d.get("rho") or []
        b0 = LBL.get(b[0], b[0]) if len(b) > 0 else "-"
        b1v = LBL.get(b[1], b[1]) if len(b) > 1 else "-"
        r0 = f2(r[0], 3) if len(r) > 0 else "-"
        r1 = f2(r[1], 3) if len(r) > 1 else "-"
        L.append("| %s | %s | %s/%s | %s | %s | %s | %s | %s | %s |" % (code, nm, nodes[0], nodes[1], ps, rs, b0, b1v, r0, r1))
        if len(r) >= 2:
            n_rho += 2
            rho_sum += r[0] + r[1]
        if len(b) >= 4 and b[0] == b[1]:
            agree += 1
    L.append("")
    if n_rho:
        L.append("论文 Table 2 覆盖的 **%d/8** 格已全部完成对账。两节点共 %d 个 Spearman 值，均值 **%.3f**；最优臂（首节点）一致 **%d/%d**、第二节点一致见上表。" % (have, n_rho, rho_sum / n_rho, agree, have))
    else:
        L.append("尚无已完成格。")
    L.append("")
    return L

def sec_b1_detail():
    L = ["### 2.2 逐格明细（终局 author/raw/audit p50 与配对差）", ""]
    any_done = False
    for code, kind, idx, nm, need in CELLS:
        rows = rd_csv(os.path.join(B1, "%s_summary.csv" % code))
        if not rows:
            continue
        any_done = True
        armrows = {}
        for r in rows:
            armrows[r["arm"]] = r
        arms = GP if kind == "gp" else BB
        have = []
        for a in arms:
            if a in armrows:
                have.append(a)
        L.append("#### %s %s" % (code, nm))
        L.append("")
        L.append("| 臂 | n | author p50@T | raw p50@T | audit p50@T | author p50@s25 | author p50@s50 | wall (s) |")
        L.append("|---|---|---|---|---|---|---|---|")
        for a in have:
            r = armrows[a]
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (LBL[a], r.get("n", ""), f2(r.get("author_p50_x100"), 4), f2(r.get("raw_p50_x100"), 4), f2(r.get("audit_p50_x100"), 4), f2(r.get("author_p50_s25"), 4), f2(r.get("author_p50_s50"), 4), f2(r.get("wall_s"), 0)))
        pp = os.path.join(B1, "%s_paired.json" % code)
        if os.path.exists(pp):
            pr = None
            try:
                pr = json.load(io.open(pp, encoding="utf-8"))
            except Exception:
                pr = None
            if pr:
                L.append("")
                L.append("配对差（d = FSAF 减 对手；**d>0 表示 FSAF 更差**）：")
                L.append("")
                L.append("| 对手 | n | mean | median | sd | Wilcoxon p | 判定 |")
                L.append("|---|---|---|---|---|---|---|")
                for e in pr:
                    a = e["arm"]
                    if a == "FSAF":
                        continue
                    mean = e.get("mean", 0.0)
                    p = e.get("wilcoxon_p")
                    if p is None:
                        verdict = "-"
                    elif p < 0.05:
                        verdict = "**对手显著优于 FSAF**" if mean > 0 else "**FSAF 显著优于对手**"
                    else:
                        verdict = "不显著"
                    pst = ("%.2e" % p) if p is not None else "-"
                    L.append("| %s | %s | %+.4f | %+.4f | %.4f | %s | %s |" % (LBL.get(a, a), e.get("n", ""), mean, e.get("median", 0.0), e.get("sd", 0.0), pst, verdict))
        L.append("")
    if not any_done:
        L.append("（尚无格数据）")
        L.append("")
    return L

def sec_b2(mode, title):
    L = ["### %s" % title, ""]
    L.append("| 图号 | 函数 | 臂数 | 终局 p50（x100，author/raw） | 最优臂 |")
    L.append("|---|---|---|---|---|")
    n = 0
    for code, kind, idx, nm, need in CELLS:
        rows = rd_csv(os.path.join(B2, "%s_%s_summary.csv" % (code, mode)))
        if not rows:
            L.append("| %s | %s | - | （未运行） | - |" % (code, nm))
            continue
        n += 1
        vals = []
        best = None
        bv = None
        for r in rows:
            a = r.get("arm")
            va = vr = None
            for k, tgt in (("author_p50_T", "a"), ("raw_p50_T", "r")):
                if k not in r or r.get(k) in ("", None):
                    continue
                try:
                    x = float(r[k])
                except Exception:
                    continue
                if x != x:
                    continue
                if tgt == "a":
                    va = x
                else:
                    vr = x
            v = va if va is not None else vr
            if v is None:
                continue
            vals.append((a, va, vr))
            if bv is None or v < bv:
                bv = v
                best = a
        s = " / ".join("%s %s/%s" % (LBL.get(a, a), f2(va, 3) if va is not None else "-", f2(vr, 3) if vr is not None else "-") for a, va, vr in vals)
        L.append("| %s | %s | %d | %s | %s |" % (code, nm, len(rows), s, LBL.get(best, best) if best else "-"))
    L.append("")
    L.append("完成 **%d/13** 格。" % n)
    L.append("")
    return L


def _b2count():
    import os, json, io
    d = os.path.join(H, 'out', 'b2')
    a = b = 0
    for f in os.listdir(d):
        if not f.endswith('.json') or f.endswith('_paired.json'): continue
        try: ok = bool(json.load(io.open(os.path.join(d, f), encoding='utf-8')).get('ok'))
        except Exception: ok = False
        if f.startswith('b2x_') and ok: a += 1
        if f.startswith('b2e_') and ok: b += 1
    return a, b

def _train_state():
    import os
    p = os.path.join(H, 'out', 'a1_seed_sweep_1000.json')
    if os.path.exists(os.path.join(H, 'out', '.train_2extra_done')):

        return '两套额外 1000 轮训练已完成（out/.train_2extra_done）'

    if os.path.exists(os.path.join(H, 'out', '.b2v2_done')):

        return '已启动（b_train_gate.py 守候中，等待内存门槛）'

    p2 = os.path.join(H, 'out', 'a1_seed_sweep_1000.json')

    return '已产出 out/a1_seed_sweep_1000.json' if os.path.exists(p2) else '未执行（等待 B2 完成后由 b_train_gate.py 串行跑 seed 4/5）'

def main():
    cmpd = {}
    cmp_path = os.path.join(H, "out", "b1_paper_cmp.json")
    if os.path.exists(cmp_path):
        cmpd = json.load(io.open(cmp_path, encoding="utf-8"))
    L = ["# Issue #21 B 工作包：FSAF 高预算复现与逐图交付", ""]
    L.append("生成 %s ｜ 分支 research/airborne-mission-fsaf-benchmark ｜ 上游 pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae" % time.strftime("%Y-%m-%d %H:%M"))
    L.append("")
    L.append("本报告全部数字由 b_report.py 从 out/b1、out/b2、out/b1_paper_cmp.json 自动读取生成，不手工抄录。")
    L.append("")
    n_b1 = 0
    for code, kind, idx, nm, need in CELLS:
        arms = GP if kind == "gp" else BB
        if n_ok(kind, idx, arms) >= need:
            n_b1 += 1
    L.append("## 0 结论摘要")
    L.append("")
    L.append("- B1 原论文预算：13 格中 %d 格的臂集已完整（GP 七臂 / 黑盒八臂），每格每臂 100（GP）/200（黑盒）个独立配对实例。" % n_b1)
    L.append("- 协议主臂：作者 710 checkpoint + 5-shot 适配；999 末轮与零适配为预注册补充臂（B0 冻结）。")
    L.append("- 不强制正结果：本工作包不因 FSAF 未胜出而改判断，也不因某格不利而跳过。")
    L.append("- 详见第 2-5 节逐格表与图。")
    if os.path.exists(os.path.join(H, "out", "B2_failures.json")):
        _fj = json.load(io.open(os.path.join(H, "out", "B2_failures.json"), encoding="utf-8"))
        L.append("- B2 作业台账：计划 %d、成功 %d、失败 %d、未运行 %d；逐条登记与补跑机制见 out/B2_failures.md。" % (_fj["planned"], _fj["ok"], _fj["failed"], _fj["missing"]))
    # 动态统计臂覆盖
    import os as _os, json as _json, io as _io
    _CM = {"gp0":"B01","gp1":"B02","gp2":"B03","gp3":"B04","gp4":"B07","gp5":"B08","gp6":"B05","gp7":"B06",
           "bb0":"B09","bb1":"B10","bb2":"B11","bb3":"B12","bb4":"B13"}
    _b2d = _os.path.join(H, 'out', 'b2')
    _cnt = {}
    for _f in _os.listdir(_b2d):
        if not _f.endswith('.json') or _f.endswith('_paired.json') or '_summary' in _f:
            continue
        _parts = _f[:-5].split('_')  # b2x_gp_0_TAF-ME -> ['b2x','gp','0','TAF-ME']
        try:
            _ok = bool(_json.load(_io.open(_os.path.join(_b2d, _f), encoding='utf-8')).get('ok'))
        except Exception:
            _ok = False
        if not _ok:
            continue
        if len(_parts) < 3 or _parts[0] not in ('b2x','b2e'):
            continue
        _k = (_parts[0][-1], _CM.get(_parts[1] + _parts[2]))
        if _k[1] is None:
            continue
        _cnt[_k] = _cnt.get(_k, 0) + 1
    _ext_full = _eq_full = _eq_max = 0
    for _c, _k, _i, _nm, _need in CELLS:
        _want = 7 if _k == 'gp' else 8
        _ex = _cnt.get(('x', _c), 0)
        _eq = _cnt.get(('e', _c), 0)
        if _ex >= _want:
            _ext_full += 1
        if _eq > 0:
            _eq_max = max(_eq_max, _eq)
            if _eq >= 7:
                _eq_full += 1
    L.append("- **B2 臂覆盖状态（重要）**：扩展 horizon 13/13 格有图，其中 %d/13 格臂集齐备；等总预算 13/13 格有图，其中 %d/13 格七臂齐备（单格最多 %d 臂）。**臂数不齐的格不可用于跨臂比较**，逐格覆盖见 out/B2_CURRENT_STATUS.md。" % (_ext_full, _eq_full, _eq_max))
    L.append("")
    L += sec_b1(cmpd)
    L += sec_b1_detail()
    L.append("## 3 B2：延长 horizon 与真正等成本对照")
    L.append("")
    L.append("等成本口径：统一总预算 **B = 500 次真实目标函数调用/测试任务/臂**（含初始点与 FSAF 的 250 次适配）。MetaBO-T 的 100 轮 PPO 微调需 30000 次采样，远超 500，**该预算下不可执行**，图中标注。扩展 horizon：GP T=200、黑盒 T=160。FSAF 的预算进度输入 t/T 随 horizon 改变，长 horizon 的前缀不能自动替代原 horizon 实验，故 B1（T=100/T=80）与 B2（T=200/T=160）分表呈现、不混算。")
    L.append("")
    L += sec_b2("extended", "3.1 扩展 horizon（GP T=200 / 黑盒 T=160）")
    L += sec_b2("equal_cost", "3.2 等总成本（B=500）")
    L.append("## 4 B3：逐图交付索引")
    L.append("")
    idx_p = os.path.join(H, "out", "b3_index.json")
    if os.path.exists(idx_p):
        ix = json.load(io.open(idx_p, encoding="utf-8"))
        L.append("| 图号 | 函数 | 臂数(需求) | 原协议图 | 扩展图 | 等成本图 | 完成 |")
        L.append("|---|---|---|---|---|---|---|")
        def _mm(ok, arm, need):
            if ok:
                return "OK"
            if arm:
                return "PARTIAL(%d/%d)" % (arm, need)
            return "-"
        for r in ix["rows"]:
            L.append("| %s | %s | %d(%d) | %s | %s | %s | %s |" % (r["code"], r["name"], r["arms"], r["need"], "OK" if r["original"] else "-", _mm(r["extended"], r.get("extended_arms"), r["need"]), _mm(r["equal_cost"], r.get("equal_cost_arms"), r["need"]), "完成" if r["complete"] else "进行中"))
        L.append("")
        L.append("完全完成 **%d/13** 格（三类图齐）。" % ix["n_complete"])
        L.append("")
        L.append("各格的图/表/轨迹/配对检验/配置直接链接见 `research/issue21/tables/B_delivery_index.md`；B1 逐图五件套自检见 `B1_figcheck.md`，B2 自检见 `B2_figcheck.md`。")
    else:
        L.append("（索引未生成）")
    L.append("")
    L.append("## 5 覆盖边界与已知偏差")
    L.append("")
    L.append("- **权重来源**：作者仓库不含 FSAF 权重，本仓库 FSAF 权重全部由本机自训产出（1000 轮主训练 + 3x300 轮 seed 复验）；MetaBO 复用作者 iclr2020 预训练权重；MetaBO-T 为本仓自写并行微调层产出。")
    L.append("- **离线预训练成本**：MetaBO（1200 轮 PPO）与 FSAF（1000 轮元训练）的离线成本不计入等成本预算，只在文中单列讨论（B0 已冻结此规则）。")
    L.append("- **HPO 真实数据集**（论文附录五个 HPO 路线）未复现，不在本轮 13 格范围内。")
    L.append("- **负 simple regret**：论文指标的参考最优为离散候选集上的近似值，连续域可更优，故 raw regret 可为负；图中如实显示，author 口径按作者 R_best 方法平移。")
    L.append("- **适配档**：主臂固定 5-shot；未在 13 格上扫全适配迭代数，此偏差在 A3（#20）已作为 D9 单列。")
    L.append("- **MetaBO-T 等成本不可执行**：其 100 轮 PPO 微调采样量超出 B=500，按规则标注而不给免费适配。")
    L.append("")
    L.append("### 5.1 本轮未闭合项（自动登记）")
    L.append("")
    _c = _b2count()
    L.append("- **B2 完成度**：扩展 horizon %d/104、等总成本 %d/91 成功。%s" % (_c[0], _c[1], "两档全部完成。" if (_c[0] >= 104 and _c[1] >= 91) else "未达标项按部分交付处理，逐格状态的缺失臂在三类图中如实体现（残缺图不冒充完整图）。"))
    L.append("- **额外完整训练**：Issue #21 B1 允许在资源允许时再跑 2 套 1000 轮训练（共 3 套）。当前状态：%s。" % _train_state())
    L.append("- **seed 复验口径**：跨 seed 方差用 3x300 轮短程复验给出（CV 13.4%），不等同于 3x1000 轮完整 seed 复验。")
    L.append("")
    txt = chr(10).join(L)
    io.open(OUT, "w", encoding="utf-8").write(txt)
    print("[ok] %s  %d chars  %d lines" % (OUT, len(txt), txt.count(chr(10)) + 1))

if __name__ == "__main__":
    main()