# -*- coding: utf-8 -*-
"""G2 评价器：Issue #23 基础修复版（相对 g1_evaluator.py 的 P0 修复）

修复项对照：
  G0 任务契约   cruise_range_km / cruise_mach 显式字段；巡航段 distance 直接等于给定值，不再循环配平总航程
  G1 几何       严格 x 校验（越界报错，不静默 clip）；保弯度翼型厚度缩放；不可变翼型文件（指纹命名）
  G3 结构重量   FLOPS 翼重驱动 OEW，DeltaW_wing(x) 进入每段 Mission 初始质量
  G4 燃油/CG    Integral_Tank 真实翼内可用容积 -> max_fuel(x)；15,000 kg 装载与 CG 校核
  G5 Mission    下降段按几何配平（idle 下限、推力非负、质量单调）；逐发动机字段；禁零填充；CL/CLmax 失速裕度
  G6 数值账本   objective（仅可行）/ diagnostic 分离；缓存键含模型版本；原子写入
"""
import os, sys, io, json, math, time, hashlib, traceback, argparse, importlib
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
WORK = r'D:/RCAIDE/research/boeing737_official/run/VnV/Vehicles'
SRC  = r'D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py'
AFDIR = os.path.join(WORK, 'Airfoils')
AFOUT = os.path.join(ROOT, 'results', 'airfoils')
CACHE = os.path.join(ROOT, 'results', 'evaluator_cache_v3.jsonl')
LEDGER = os.path.join(ROOT, 'results', 'evaluator_ledger_v3.jsonl')

MODEL_VERSION = 'g2.3.0'
MODEL_TAG = MODEL_VERSION.replace('.', '')

# ---------------- 版本变更记录 ----------------
# g2.2.0 -> g2.3.0（用户 2026-12-15 20:18 决定；#26 评论 7734846583）
#   alpha-only VLM 评价器：Mach 仅 6 个亚声速点 [0.1,0.3,0.5,0.65,0.85,0.9]，
#   AoA 仅 5 点 [-2,0,2,5,8] deg；只保留 alpha 扫掠，删除 beta/u/q/p/r 与四个控制面
#   导数扫掠（缺失导数按 0）。VLM 调用 275 -> 30 次/几何。
#   x0@T01: 4161.436065950838 -> 4161.444669708770 kg（+0.0086 kg，用户接受）。
#   旧 g2.2.0 的 T01/T05 及全部旧 cache/ledger 作废；使用新的
#   evaluator_cache_v3 / evaluator_ledger_v3 与新 arms 命名空间。
# g2.0.0 -> g2.1.0（Lead 指示「按可行的设置」，2026-12-13）
#   下降率由 (8.0, 8.0, 6.0) 冻结为 (6.0, 6.0, 4.0) m/s。
#   理由：见 reports/G5_descent_rate_choice.md。RCAIDE 现有段类型下「放开下降率」无实现路径
#     - Constant_Throttle_Constant_Speed：iterate.unknowns.mission=skip，未知量不参与求解，
#       dt 由初值直接算出，实测为负（-243 ~ -463 s）、推力恒 0、油耗 0
#     - Linear_Speed_Constant_Rate + throttle.bounds + optimize：下降段 conv=False
#   降低固定下降率是唯一可行路径。实测 6.0/6.0/4.0 下 4 个测试构型全部可行
#   （含历史不可行的 span_hi），descent_2 最小推力从临界（+77 ~ -155 N）升到 +9,000 N 量级。
#   代价：x0@D01 基准油耗 3651.682 -> 3992.146 kg（+9.32%），构型排序翻转
#   （8.0 档 thin 最优 -> 6.0 档 span_hi 最优）。这是任务定义选择，不是物理结论。
#   本次变更使 MODEL_VERSION 提升，旧缓存（g2.0.0）自动失效。

# ---------------- 契约变更（Issue #23 2.3 强制要求） ----------------
# #22 A0 表把 x13/x14 定义为「内/外翼相对厚度 t/c，源码基准 0.10，范围 0.09-0.13」。
# 实测四个翼型文件的真实 t/c 为 root 0.15374 / yehudi 0.12573 / section_2 0.10029 /
# tip 0.10801，其中 root 与 yehudi 落在声明范围 [0.09,0.13] 之外。
# Issue #23 2.3 明确要求「基准缩放系数 k_i=k_o=1.0 必须还原原始翼型文件几何」，
# 因此本评价器把 x13/x14 重定义为厚度缩放系数：基准 1.0 = 原始翼型文件，
# 范围 [0.85, 1.20]（与已验证的缩放线性区间一致）。
# 这是一次契约变更，需在 A-GO 回执中显式声明并取得确认。

# ---------------- G0 任务契约冻结（Issue #23 1.1 / 1.2） ----------------
FROZEN = dict(
    oew_ref_kg   = 41413.0,     # 基准 OEW（x0 校准点，非模型反推）
    payload_kg   = 17000.0,
    fuel_start_kg= 15000.0,
    reserve_kg   = 1500.0,      # 研究统一储备约束，非法规
    mtow_kg      = 79016.0,
    mzfw_kg      = 62731.0,
    cruise_alt_m = 10668.0,
    h0_m         = 0.0,  v0_ms = 125.0,
    hf_m         = 1500.0, vf_ms = 145.0,
    max_mach     = 0.82,
    min_tas_ms   = 100.0,
    max_alt_m    = 12000.0,
    climb_rates  = (10.0, 7.0, 6.0),
    # 下降率（Lead 指示「按可行的设置」冻结为 6.0/6.0/4.0）
    # 原值 (8.0, 8.0, 6.0) 会使 descent_2 推力需求趋零并越界（见 G5_descent_rate_choice.md）
    descent_rates= (6.0, 6.0, 4.0),
    # ---------------- G4 CG 原生执行（Lead 指示第 1 项）----------------
    # RCAIDE 原生重心链：打开 run_weights_analysis 让 FLOPS 填充组件质量，
    # 打开 run_center_of_gravity_analysis 让 update_center_of_gravity 逐点更新
    # conditions.weights.vehicle.global_center_of_gravity。
    # 实测 x0@D01：CG 全程前移 +0.10533 m，Iyy 3.7118e6 -> 3.7073e6，
    # 目标油耗与关闭 CG 时完全一致，即 CG 链路不改变目标值（验证于 8.0 档下降率）。
    enable_native_cg = True,
    tol_mass_kg  = 0.01,
    tol_fuel_rel = 1e-3,
    fuel_density = 804.0,       # Jet A, kg/m3
    # 油箱：前/后梁之间，root..section_2，重力效率
    tank_chord_start = 0.10,
    tank_chord_end   = 0.75,
    tank_grav_eff    = 0.90,
    tank_mesh_scale  = 0.85,
    tank_span_bounds = ('root', 'section_2'),
    # 失速裕度
    stall_margin = 1.30,        # CL 不得超过 CLmax / 1.30
)

# ---------------- 任务族（Issue #22 B1，Issue #23 1.1） ----------------
TASK_MATRIX = {
    'D01': dict(cruise_range_km=500.0,  cruise_mach=0.765),
    'D02': dict(cruise_range_km=950.0,  cruise_mach=0.795),
    'F01': dict(cruise_range_km=700.0,  cruise_mach=0.785),
    'T01': dict(cruise_range_km=550.0,  cruise_mach=0.755),
    'T02': dict(cruise_range_km=600.0,  cruise_mach=0.785),
    'T03': dict(cruise_range_km=850.0,  cruise_mach=0.755),
    'T04': dict(cruise_range_km=900.0,  cruise_mach=0.785),
    'T05': dict(cruise_range_km=350.0,  cruise_mach=0.770),
    'T06': dict(cruise_range_km=1150.0, cruise_mach=0.785),
}
for _i, _m in ((1, 0.740), (2, 0.770), (3, 0.800)):
    for _r in (450.0, 700.0, 1000.0):
        _n = 'S%02d' % ((_i - 1) * 3 + (1 if _r == 450.0 else 2 if _r == 700.0 else 3))
        TASK_MATRIX[_n] = dict(cruise_range_km=_r, cruise_mach=_m)

# ---------------- G1 14D 契约 ----------------
VARS = [
    ('x1',  'root_chord_m',             7.760,    7.0,   8.5),
    ('x2',  'kink_chord_m',             3.880,    3.3,   4.5),
    ('x3',  'section2_chord_m',         1.7072,   1.4,   2.0),
    ('x4',  'tip_chord_m',              0.782,    0.65,  0.95),
    ('x5',  'span_m',                   34.32,    32.0,  36.0),
    ('x6',  'inboard_sweep_deg',        28.225,   23.0,  34.0),
    ('x7',  'outboard_sweep_deg',       25.0,     20.0,  32.0),
    ('x8',  'kink_eta',                 0.324,    0.25,  0.40),
    ('x9',  'kink_twist_deg',           0.047193, -1.5,  2.0),
    ('x10', 'outboard_twist_delta_deg', 0.0,      -2.0,  1.5),
    ('x11', 'inboard_dihedral_deg',     2.5,      0.0,   5.0),
    ('x12', 'outboard_dihedral_deg',    5.5,      2.0,   8.0),
    ('x13', 'inboard_tc_scale',        1.00,     0.85,  1.20),
    ('x14', 'outboard_tc_scale',       1.00,     0.85,  1.20),
]
X0 = {n: b for n, _, b, _, _ in VARS}
LO = {n: lo for n, _, _, lo, _ in VARS}
HI = {n: hi for n, _, _, _, hi in VARS}
NAMES = [v[0] for v in VARS]
UNITS = {v[0]: v[1] for v in VARS}

AF_FILES = {
    'root':      'transonic_wing_root_section_airfoil.txt',
    'yehudi':    'transonic_wing_inboard_section_airfoil.txt',
    'section_2': 'transonic_wing_outboard_section_airfoil.txt',
    'tip':       'transonic_wing_tip_section_airfoil.txt',
}
AF_SHA = {
    'root':      '66ab59db49d0c709b580e003a0888fa1fb148065d542e2fcfe3b62927bc00d3c',
    'yehudi':    '6e635ae65e399706c02484b70d7ba85e476a6f0b1eb5376fac53ecca293c31b3',
    'section_2': '284f0dd787182596d45dfe1d2707d48688f5b9fe5d871dc66f4be34028431ba1',
    'tip':       '68fde1c9a9b7d3f4b78e0a9edb29060dd8bdca9627071d47ca68c9115c1c3a09',
}
# 实测翼型真实 t/c（import_airfoil_geometry）
AF_BASE_TC = {'root': 0.15374232, 'yehudi': 0.12572811, 'section_2': 0.10028694, 'tip': 0.10800627}
AF_BASE_CAMBER = {'root': 0.01914509, 'yehudi': 0.01548216, 'section_2': 0.01450232, 'tip': 0.01576490}


class InputError(Exception):
    pass


# ---------------- G1 严格输入校验（Issue #23 2.1 / 7） ----------------
def validate_x(x):
    """严格校验：缺维 / 非有限 / 越界一律报错，不静默裁剪。返回 (原始请求, 实际执行)。"""
    if not isinstance(x, dict):
        raise InputError('X_NOT_DICT')
    missing = [k for k in NAMES if k not in x]
    if missing:
        raise InputError('X_MISSING_DIMENSION:' + ','.join(missing))
    extra = [k for k in x if k not in NAMES]
    if extra:
        raise InputError('X_UNKNOWN_DIMENSION:' + ','.join(sorted(extra)))
    req, exe = {}, {}
    for k in NAMES:
        v = x[k]
        if isinstance(v, bool) or not isinstance(v, (int, float, np.floating, np.integer)):
            raise InputError('X_NOT_NUMERIC:%s=%r' % (k, v))
        fv = float(v)
        if not math.isfinite(fv):
            raise InputError('X_NONFINITE:%s=%r' % (k, v))
        req[k] = fv
        if fv < LO[k] or fv > HI[k]:
            raise InputError('X_OUT_OF_BOUNDS:%s=%.6g not in [%.6g, %.6g]' % (k, fv, LO[k], HI[k]))
        exe[k] = fv
    return req, exe


def validate_task(task):
    """任务只接受 cruise_range_km + cruise_mach；旧 range_km 显式拒绝。"""
    if not isinstance(task, dict):
        raise InputError('TASK_NOT_DICT')
    if 'range_km' in task:
        raise InputError('TASK_LEGACY_FIELD:range_km 已废弃，正式任务只用 cruise_range_km')
    for k in ('cruise_range_km', 'cruise_mach'):
        if k not in task:
            raise InputError('TASK_MISSING_FIELD:%s' % k)
    r = float(task['cruise_range_km']); m = float(task['cruise_mach'])
    if not (math.isfinite(r) and r > 0):
        raise InputError('TASK_BAD_CRUISE_RANGE:%r' % task['cruise_range_km'])
    if not (math.isfinite(m) and 0.0 < m <= FROZEN['max_mach']):
        raise InputError('TASK_MACH_OUT_OF_ENVELOPE:%.4f' % m)
    return {'cruise_range_km': r, 'cruise_mach': m}


def model_fingerprint(x, task, extra=None):
    blob = dict(x={k: round(x[k], 10) for k in NAMES}, task=task, frozen=FROZEN,
                model=MODEL_VERSION, af_sha=AF_SHA)
    if extra:
        blob.update(extra)
    return hashlib.sha256(json.dumps(blob, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ---------------- G1 保弯度翼型厚度缩放（Issue #23 2.3） ----------------
_AF_RAW = {}


def _read_airfoil(path):
    """解析原始 Lednicer 文件。返回 (header2行, upper点, lower点)。"""
    raw = io.open(path, encoding='utf-8').read().splitlines()
    header = raw[:2]
    up, lo, cur = [], [], 'skip'
    for ln in raw[2:]:
        s = ln.strip()
        if s == '':
            cur = 'up' if cur == 'skip' else 'lo'
            continue
        p = s.split()
        (up if cur == 'up' else lo).append((float(p[0]), float(p[1])))
    return header, np.array(up), np.array(lo)


def _write_airfoil(path, header, up, lo):
    lines = [header[0], header[1], '']
    for xx, yy in up:
        lines.append('  %.6f  %.6f' % (xx, yy))
    lines.append('')
    for xx, yy in lo:
        lines.append('  %.6f  %.6f' % (xx, yy))
    io.open(path, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')


def _load_raw_airfoils():
    if _AF_RAW:
        return _AF_RAW
    for seg, fn in AF_FILES.items():
        p = os.path.join(AFDIR, fn)
        h, up, lo = _read_airfoil(p)
        # 上下表面站位对齐（原始文件部分翼型站位不一致）
        if not np.allclose(up[:, 0], lo[:, 0], atol=1e-9):
            yl = np.interp(up[:, 0], lo[:, 0], lo[:, 1])
            lo = np.column_stack([up[:, 0], yl])
        _AF_RAW[seg] = (h, up, lo)
    return _AF_RAW


def make_airfoils(x):
    """按 x13/x14 生成保弯度的厚度缩放翼型。文件不可变：按内容指纹命名，重复调用复用。

    返回 {segment: 文件路径}。k=1.0 时与原始文件逐点一致（已验证）。
    """
    raw = _load_raw_airfoils()
    os.makedirs(AFOUT, exist_ok=True)
    # x13/x14 是厚度缩放系数：k=1.0 精确还原原始翼型文件（Issue #23 2.3）
    out = {}
    for seg, (h, up, lo) in raw.items():
        k = x['x13'] if seg in ('root', 'yehudi') else x['x14']
        yc = (up[:, 1] + lo[:, 1]) / 2.0
        t = up[:, 1] - lo[:, 1]
        up2 = np.column_stack([up[:, 0], yc + k * t / 2.0])
        lo2 = np.column_stack([lo[:, 0], yc - k * t / 2.0])
        tmp = os.path.join(AFOUT, '_tmp_%s_%d.txt' % (seg, os.getpid()))
        _write_airfoil(tmp, h, up2, lo2)
        digest = hashlib.sha256(io.open(tmp, 'rb').read()).hexdigest()[:16]
        dst = os.path.join(AFOUT, '%s_%s.txt' % (seg, digest))
        if not os.path.exists(dst):
            os.replace(tmp, dst)      # 原子替换，避免并发读到半成品
        else:
            os.remove(tmp)
        out[seg] = dst
    return out


def airfoil_fingerprint(af_paths):
    return {seg: hashlib.sha256(io.open(p, 'rb').read()).hexdigest()[:16]
            for seg, p in af_paths.items()}


# ---------------- G1 几何写入 ----------------
def apply_geometry(wing, x, af_paths):
    rc = x['x1']
    wing.chords.root = rc
    s = wing.segments
    s['root'].root_chord_percent       = 1.0
    s['yehudi'].root_chord_percent     = x['x2'] / rc
    s['section_2'].root_chord_percent  = x['x3'] / rc
    s['tip'].root_chord_percent        = x['x4'] / rc
    wing.spans.projected = x['x5']
    s['root'].sweeps.quarter_chord     = math.radians(x['x6'])
    s['yehudi'].sweeps.quarter_chord   = math.radians(x['x7'])
    s['yehudi'].percent_span_location  = x['x8']
    s['yehudi'].twist                  = math.radians(x['x9'])
    s['section_2'].twist               = math.radians(0.00258 + x['x10'])
    s['tip'].twist                     = math.radians(x['x10'])
    s['root'].dihedral_outboard        = math.radians(x['x11'])
    s['yehudi'].dihedral_outboard      = math.radians(x['x12'])
    s['section_2'].dihedral_outboard   = math.radians(x['x12'])
    for seg in ('root', 'yehudi', 'section_2', 'tip'):
        # 几何链会用翼型文件的真实 t/c 覆盖此字段，这里仅作记录
        s[seg].thickness_to_chord = (AF_BASE_TC[seg] * x['x13'] if seg in ('root', 'yehudi')
                                     else AF_BASE_TC[seg] * x['x14'])
        s[seg].airfoil.coordinate_file = af_paths[seg]


def load_ns():
    src = io.open(SRC, encoding='utf-8').read()
    ns = {'__file__': SRC, '__name__': '__main__'}
    exec(compile(src[:src.index('# BLOCK 19')], SRC, 'exec'), ns)
    return ns




# ---------------- g2.3.0 alpha-only VLM 代理（#26 评论 7734846583） ----------------
# 仅亚声速 6 Mach × 5 AoA 的 alpha 扫掠（30 次 VLM/几何）。
# 不再训练 β/u/q/p/r 与四个控制面导数场；evaluate_surrogate 缺失的导数场按 0。
VLM_TRAINING_MACH = [0.1, 0.3, 0.5, 0.65, 0.85, 0.9]
VLM_TRAINING_AOA_DEG = [-2.0, 0.0, 2.0, 5.0, 8.0]
_VLM_ALPHA_ONLY_INSTALLED = False
_VLM_CALLS = 0


def reset_vlm_calls():
    global _VLM_CALLS
    _VLM_CALLS = 0


def vlm_call_count():
    return _VLM_CALLS


def _alpha_train_model(aerodynamics, Mach, vehicle):
    """只算 6 Mach × 5 AoA 的 alpha 网格（RCAIDE train_model 的子集口径）。"""
    import RCAIDE
    from RCAIDE.Framework.Core import Data
    from copy import deepcopy
    TV = importlib.import_module(
        'RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.train_VLM_surrogates')
    settings = aerodynamics.settings
    AoA = aerodynamics.training.angle_of_attack
    training = Data()
    training.Mach = Mach
    len_Mach = len(Mach)
    len_AoA = len(AoA)
    AoAs = np.atleast_2d(np.tile(AoA, len_Mach).T.flatten()).T
    Machs = np.atleast_2d(np.repeat(Mach, len_AoA)).T
    conditions = RCAIDE.Framework.Mission.Common.Results()
    conditions.freestream.mach_number = Machs
    conditions.aerodynamics.angles.alpha = np.ones_like(Machs) * AoAs
    conditions.aerodynamics.angles.beta = np.zeros_like(Machs) * AoAs
    conditions.freestream.velocity = np.zeros_like(Machs) * AoAs
    conditions.static_stability.pitch_rate = np.zeros_like(Machs) * AoAs
    conditions.static_stability.roll_rate = np.zeros_like(Machs) * AoAs
    conditions.static_stability.yaw_rate = np.zeros_like(Machs) * AoAs
    clean = deepcopy(vehicle)
    for wing in clean.wings:
        wing.control_surfaces = []
    V = TV.call_VLM(conditions, settings, clean)
    training.Clift_spanwise = V.sectional_CLift.reshape(
        len_Mach, len_AoA, np.shape(V.sectional_CLift)[1]).transpose(1, 0, 2)
    training.Clift_alpha = np.reshape(V.CLift, (len_Mach, len_AoA)).T
    training.Cdrag_induced_alpha = np.reshape(V.CDrag_induced, (len_Mach, len_AoA)).T
    training.CX_alpha = np.reshape(V.CX, (len_Mach, len_AoA)).T
    training.CY_alpha = np.reshape(V.CY, (len_Mach, len_AoA)).T
    training.CZ_alpha = np.reshape(V.CZ, (len_Mach, len_AoA)).T
    training.CL_alpha = np.reshape(V.CL, (len_Mach, len_AoA)).T
    training.CM_alpha = np.reshape(V.CM, (len_Mach, len_AoA)).T
    training.CN_alpha = np.reshape(V.CN, (len_Mach, len_AoA)).T
    training.CM_0 = training.CM_alpha[2].copy()   # AoA[2] == 0 deg
    dA = (AoA[0] - AoA[1])
    for fld in ('Clift', 'CX', 'CZ', 'CM'):
        src = getattr(training, fld + '_alpha')
        setattr(training, 'd' + fld + '_dalpha', (src[0, :] - src[1, :]) / dA)
    return training


def _alpha_build_surrogates(aerodynamics, vehicle):
    """只构建 alpha 目标量 + CM_0 + 4 个 alpha 导数；其余为 no_surrogate(None)。"""
    from scipy.interpolate import RegularGridInterpolator, interp1d
    BV = importlib.import_module(
        'RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.build_VLM_surrogates')
    training = aerodynamics.training.subsonic
    mach = np.asarray(aerodynamics.training.Mach, float)
    aoa = np.asarray(aerodynamics.training.angle_of_attack, float)
    sur = BV.no_surrogate(aerodynamics, training, vehicle)
    for fld in ('Clift_alpha', 'Cdrag_induced_alpha', 'CX_alpha', 'CY_alpha', 'CZ_alpha',
                'CL_alpha', 'CM_alpha', 'CN_alpha', 'Clift_spanwise'):
        setattr(sur, fld, RegularGridInterpolator(
            (aoa, mach), np.asarray(getattr(training, fld)), method='linear',
            bounds_error=False, fill_value=None))
    sur.CM_0 = interp1d(mach, np.asarray(training.CM_0), kind='linear',
                        bounds_error=False, fill_value='extrapolate')
    for fld in ('dClift_dalpha', 'dCX_dalpha', 'dCZ_dalpha', 'dCM_dalpha'):
        setattr(sur, fld, interp1d(mach, np.asarray(getattr(training, fld)), kind='linear',
                                   bounds_error=False, fill_value='extrapolate'))
    aerodynamics.surrogates.subsonic = sur
    aerodynamics.surrogates.supersonic = BV.no_surrogate(aerodynamics, None, vehicle)
    aerodynamics.surrogates.transonic = BV.no_surrogate(aerodynamics, None, vehicle)
    return


def _install_alpha_only_vlm():
    """一次性把 g2.3.0 的 alpha-only 训练/构建/评估接到 RCAIDE（只在本进程内）。"""
    global _VLM_ALPHA_ONLY_INSTALLED
    if _VLM_ALPHA_ONLY_INSTALLED:
        return True
    TV = importlib.import_module(
        'RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.train_VLM_surrogates')
    BV = importlib.import_module(
        'RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.build_VLM_surrogates')
    EV = importlib.import_module(
        'RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.evaluate_VLM')
    VMOD = importlib.import_module('RCAIDE.Framework.Analyses.Aerodynamics.Vortex_Lattice_Method')
    _orig_csd = EV.compute_stability_derivative

    def _csd(sub_sur, trans_sur, sup_sur, h_sub, h_sup, Mach):
        # g2.3.0：被删掉的 β/u/q/p/r/控制面导数场 (None) 按 0 处理。
        if sub_sur is None:
            return np.zeros_like(np.asarray(Mach, float))
        return _orig_csd(sub_sur, trans_sur, sup_sur, h_sub, h_sup, Mach)

    _orig_vlm = TV.VLM

    def _counted_vlm(*args, **kwargs):
        global _VLM_CALLS
        _VLM_CALLS += 1
        return _orig_vlm(*args, **kwargs)

    TV.train_model = _alpha_train_model
    EV.compute_stability_derivative = _csd
    BV.build_VLM_surrogates = _alpha_build_surrogates
    VMOD.build_VLM_surrogates = _alpha_build_surrogates
    TV.VLM = _counted_vlm
    _VLM_ALPHA_ONLY_INSTALLED = True
    return True

def build_env(x, af_paths, do_geometry=True):
    _install_alpha_only_vlm()
    ns = load_ns()
    veh = ns['vehicle_setup']()
    cfgs = ns['configs_setup'](veh)
    an = ns['analyses_setup'](cfgs)
    a = an['cruise']
    apply_geometry(a.vehicle.wings['main_wing'], x, af_paths)
    if do_geometry:
        from RCAIDE.Library.Mission.Common.Pre_Process.geometry import geometry_preprocess_routine
        geometry_preprocess_routine(a)
    for _an in an.values():
        _an.aerodynamics.training.Mach = np.asarray(VLM_TRAINING_MACH, dtype=float)
        _an.aerodynamics.training.angle_of_attack = np.deg2rad(
            np.asarray(VLM_TRAINING_AOA_DEG, dtype=float))
    return ns, an


# ---------------- G3 结构重量（FLOPS 翼重 -> OEW） ----------------
def wing_weight_flops(a, wing, fidelity='Simple'):
    from RCAIDE.Library.Methods.Mass_Properties.Weight_Buildups.Conventional.Transport.FLOPS \
        import compute_wing_weight as fww
    cs = wing.control_surfaces.flap
    wing.flap_ratio = float(cs.area) / float(wing.areas.reference)
    return float(fww(a.vehicle, wing, 0.0, fidelity, a.weights.settings, 1))


def structural_mass(a, an, x):
    """返回 (OEW, W_wing, 增量, 结构诊断)。OEW(x0) 校准为 41413 kg。"""
    w = a.vehicle.wings['main_wing']
    ww = wing_weight_flops(a, w, 'Simple')
    # 基准翼重：同一分析链在 x0 下重算一次
    a0 = build_env(X0, make_airfoils(X0))[1]['cruise']
    ww0 = wing_weight_flops(a0, a0.vehicle.wings['main_wing'], 'Simple')
    dW = ww - ww0
    oew = FROZEN['oew_ref_kg'] + dW
    diag = {
        'W_wing_x': ww, 'W_wing_x0': ww0, 'delta_W_wing': dW,
        'OEW': oew, 'OEW_ref': FROZEN['oew_ref_kg'],
        'model': 'FLOPS-Simple',
        'span_m': float(w.spans.projected), 'S_ref': float(w.areas.reference),
        'AR': float(w.aspect_ratio), 'sweep_qc_deg': float(math.degrees(w.sweeps.quarter_chord)),
        't_c': float(w.thickness_to_chord), 'taper': float(w.taper),
    }
    return oew, ww, dW, diag


def enable_cg_analysis(an):
    """打开 RCAIDE 原生重心链（Lead 指示第 1 项）。

    三个开关的作用（已实测验证）：
      run_weights_analysis            = True  让 FLOPS 填充组件质量，
                                             否则全部结构组件 mass=0，CG 求和退化为 nan
      run_center_of_gravity_analysis  = True  启用 update_center_of_gravity 逐点更新
                                             conditions.weights.vehicle.global_center_of_gravity
      run_moments_of_inertia_analysis = True  同步更新转动惯量

    注意：run_weights_analysis=True 会改写 vehicle.mass_properties.operating_empty，
    必须在 fix_mass() 之前调用，由 fix_mass() 重新指定契约 OEW。
    """
    if not FROZEN.get('enable_native_cg', False):
        return False
    for tag, a in an.items():
        wt = a.weights
        wt.settings.run_weights_analysis = True
        wt.settings.run_center_of_gravity_analysis = True
        wt.settings.run_moments_of_inertia_analysis = True
        wt.settings.overwrite_operating_empty_weight = False
        wt.settings.update_fuel_mass = False
        wt.settings.update_max_fuel_mass = False
        wt.print_weight_analysis_report = False
        try:
            a.geometry.settings.update_max_fuel = False
        except Exception:
            pass
        mp = a.vehicle.mass_properties
        mp.max_takeoff = FROZEN['mtow_kg']
        mp.max_zero_fuel = FROZEN['mzfw_kg']
        mp.max_fuel = FROZEN['fuel_start_kg']
        mp.payload = FROZEN['payload_kg']
        mp.fuel = FROZEN['fuel_start_kg']
        try:
            wt.evaluate(a.vehicle)
        except Exception:
            pass
    return True


def fix_mass(an, oew):
    m_start = oew + FROZEN['payload_kg'] + FROZEN['fuel_start_kg']
    for tag, a in an.items():
        wt = a.weights
        wt.settings.overwrite_operating_empty_weight = False
        # CG 原生链需要 FLOPS 填充组件质量；OEW 由下方显式指定覆盖
        wt.settings.run_weights_analysis = bool(FROZEN.get('enable_native_cg', False))
        wt.settings.update_fuel_mass = False
        wt.settings.update_max_fuel_mass = False
        wt.print_weight_analysis_report = False
        try: a.geometry.settings.update_max_fuel = False
        except Exception: pass
        mp = a.vehicle.mass_properties
        mp.operating_empty = oew
        mp.payload = FROZEN['payload_kg']
        mp.max_payload = FROZEN['payload_kg']
        mp.fuel = FROZEN['fuel_start_kg']
        mp.max_takeoff = FROZEN['mtow_kg']
        mp.max_zero_fuel = FROZEN['mzfw_kg']
        mp.takeoff = m_start
        net = a.vehicle.networks['fuel']
        for fl in net.fuel_lines.values():
            for tk in fl.fuel_tanks.values():
                tk.fuel.mass_properties.mass = FROZEN['fuel_start_kg']
    return m_start


# ---------------- G4 翼内燃油容积（Integral_Tank） ----------------
def wing_tank_volume(a):
    """真实翼内可用容积：前/后梁之间，root..section_2，重力效率折减。

    用自实现 wing_tank.py，规避 RCAIDE compute_segment_meshes 的 MultiPolygon 缺陷。
    """
    sys.path.insert(0, HERE)
    from wing_tank import wing_tank_volume as _wtv
    w = a.vehicle.wings['main_wing']
    r = _wtv(w, FROZEN['tank_chord_start'], FROZEN['tank_chord_end'],
             FROZEN['tank_mesh_scale'], FROZEN['tank_span_bounds'])
    nv = float(r['net_volume_m3'])
    dens = FROZEN['fuel_density']
    max_fuel = nv * dens * FROZEN['tank_grav_eff']
    return {'net_volume_m3': nv, 'density': dens,
            'max_fuel_kg': max_fuel,
            'gross_before_scale_m3': r.get('gross_before_scale_m3'),
            'gravimetric_efficiency': FROZEN['tank_grav_eff'],
            'chord_range': [FROZEN['tank_chord_start'], FROZEN['tank_chord_end']],
            'span_bounds': list(FROZEN['tank_span_bounds']),
            'mesh_scale': FROZEN['tank_mesh_scale'],
            'per_segment': r.get('per_segment', []),
            'warnings': r.get('warnings', []),
            'fuel_cg': [r.get('centroid')] if r.get('centroid') else None,
            'ok': r.get('ok', False)}


# ---------------- G2 气动有效域记录 ----------------
AERO_DOMAIN = {
    'solver': 'VLM surrogate + RCAIDE Common.Drag chain',
    'compressibility': 'Shevell/AA241 亚声速关联，Mcc 由 LE 后掠 + t/c + CL 决定',
    'subsonic_transonic_blend': [0.70, 0.95],
    'supersonic_drag_rise': [0.95, 1.15],
    'vlm_training_mach': [0.1, 0.3, 0.5, 0.65, 0.85, 0.9],
    'vlm_training_aoa_deg': [-2.0, 0.0, 2.0, 5.0, 8.0],
    'vlm_alpha_only': True,
    'vlm_calls_per_geometry': 30,
    'note': ('g2.3.0 alpha-only VLM：仅亚声速 6 Mach × 5 AoA 的 alpha 扫掠（30 次 VLM/几何）；'
             '删除 β/u/q/p/r 与四个控制面导数扫掠，缺失导数场按 0。g2.2.0 旧网格为 11 Mach × 7 AoA = 275 次。'),
}


def critical_mach(wing, CL):
    """AA241 关联：Mcc*cos(LE) = 0.9223 - 1.1539 t/c_eff - 0.3045 CL_eff + ..."""
    sw = wing.sweeps.leading_edge
    tc = wing.thickness_to_chord / np.cos(sw)
    cl = CL / (np.cos(sw) ** 2)
    mcc_cos = (0.922321524499352 - 1.153885166170620 * tc - 0.304541067183461 * cl
               + 0.332881324404729 * tc * tc + 0.467317361111105 * tc * cl
               + 0.087490431201549 * cl * cl)
    return float(mcc_cos / np.cos(sw))


def compressibility_drag(wing, M, CL):
    sw = wing.sweeps.leading_edge
    Mcc = critical_mach(wing, CL)
    return float(0.0019 * (M / Mcc) ** 14.641 * (np.cos(sw) ** 3))


# ---------------- G5 七段 Mission（巡航距离直接给定） ----------------
def tas_at(h, mach):
    import RCAIDE
    ATM = RCAIDE.Framework.Analyses.Atmospheric.US_Standard_1976()
    st = ATM.compute_values(np.array([[float(h)]]))
    return mach * float(np.ravel(st.speed_of_sound)[0])


def mk_seg(Seg, tag, kind, **kw):
    cls = Seg
    for k in kind.split('.'):
        cls = getattr(cls, k)
    sg = cls()
    sg.tag = tag
    for k, v in kw.items():
        setattr(sg, k, v)
    sg.flight_dynamics.force_x = True
    sg.flight_dynamics.force_z = True
    sg.assigned_control_variables.throttle.active = True
    sg.assigned_control_variables.throttle.assigned_propulsors = [['starboard_propulsor', 'port_propulsor']]
    sg.assigned_control_variables.pitch_angle.active = True
    return sg


def build_mission(Seg, analyses, task):
    """巡航段 distance 直接等于 cruise_range_km，不做任何总航程配平循环。"""
    import RCAIDE
    m = RCAIDE.Framework.Mission.Sequential_Segments()
    m.tag = 'fsaf_g2_mission'
    base = RCAIDE.Framework.Mission.Segments.Segment()
    base.state.numerics.solver.type = 'root_finder'
    m.base_segment = base
    hc = FROZEN['cruise_alt_m']
    mc = task['cruise_mach']
    TAS_C = tas_at(hc, mc)
    cr = FROZEN['climb_rates']; dr = FROZEN['descent_rates']
    segs = [
        mk_seg(Seg, 'climb_1', 'Climb.Constant_Speed_Constant_Rate',
               altitude_start=FROZEN['h0_m'], altitude_end=3000.0,
               air_speed=FROZEN['v0_ms'], climb_rate=cr[0]),
        mk_seg(Seg, 'climb_2', 'Climb.Linear_Speed_Constant_Rate',
               altitude_start=3000.0, altitude_end=8000.0,
               air_speed_start=FROZEN['v0_ms'], air_speed_end=190.0, climb_rate=cr[1]),
        mk_seg(Seg, 'climb_3', 'Climb.Linear_Speed_Constant_Rate',
               altitude_start=8000.0, altitude_end=hc,
               air_speed_start=None, air_speed_end=TAS_C, climb_rate=cr[2]),
        mk_seg(Seg, 'cruise', 'Cruise.Constant_Mach_Constant_Altitude',
               altitude=hc, mach_number=mc,
               distance=task['cruise_range_km'] * 1000.0),
        mk_seg(Seg, 'descent_1', 'Descent.Linear_Speed_Constant_Rate',
               altitude_start=hc, altitude_end=8000.0,
               air_speed_start=None, air_speed_end=200.0, descent_rate=dr[0]),
        mk_seg(Seg, 'descent_2', 'Descent.Linear_Speed_Constant_Rate',
               altitude_start=8000.0, altitude_end=4000.0,
               air_speed_start=None, air_speed_end=170.0, descent_rate=dr[1]),
        mk_seg(Seg, 'descent_3', 'Descent.Linear_Speed_Constant_Rate',
               altitude_start=4000.0, altitude_end=FROZEN['hf_m'],
               air_speed_start=None, air_speed_end=FROZEN['vf_ms'], descent_rate=dr[2]),
    ]
    for s in segs:
        s.analyses.extend(analyses)
        m.append_segment(s)
    return m


# ---------------- G5/G6 提取：禁零填充，逐发动机 ----------------
REQUIRED_SEG_FIELDS = ('t', 'alt', 'tas', 'mach', 'range', 'mass', 'mdot', 'cl', 'cd', 'thrust')


class FieldError(Exception):
    pass


def _arr(obj, name, n, seg, col=None):
    """取字段；缺失/长度不符/非有限一律抛错，绝不填零。
    col 指定时取二维数组的该列（position_vector 取 x 分量）。"""
    try:
        v = obj[name] if isinstance(obj, dict) else getattr(obj, name)
    except Exception:
        raise FieldError('FAIL_MISSING_FIELD:%s.%s' % (seg, name))
    raw = np.asarray(v, float)
    if col is not None and raw.ndim == 2:
        if raw.shape[1] <= col:
            raise FieldError('FAIL_COLUMN_MISSING:%s.%s[:,%d]' % (seg, name, col))
        a = raw[:, col].ravel()
    else:
        a = raw.ravel()
    if a.size == 0:
        raise FieldError('FAIL_EMPTY_FIELD:%s.%s' % (seg, name))
    if a.size < n:
        raise FieldError('FAIL_LENGTH_MISMATCH:%s.%s(%d<%d)' % (seg, name, a.size, n))
    a = a[:n]
    if not np.all(np.isfinite(a)):
        raise FieldError('FAIL_NONFINITE:%s.%s' % (seg, name))
    return a


def extract(res):
    out = []
    for s in res.segments:
        c = s.state.conditions
        tag = s.tag
        t_raw = getattr(c.frames.inertial, 'time', None)
        if t_raw is None:
            raise FieldError('FAIL_MISSING_FIELD:%s.time' % tag)
        t = np.asarray(t_raw, float).ravel()
        if t.size == 0:
            raise FieldError('FAIL_EMPTY_FIELD:%s.time' % tag)
        n = len(t)
        # TAS：速度矢量模长
        vel = getattr(c.freestream, 'velocity', None)
        if vel is None:
            raise FieldError('FAIL_MISSING_FIELD:%s.velocity' % tag)
        vv = np.asarray(vel, float)
        tas = np.linalg.norm(vv, axis=1).ravel()[:n]
        # 推力：body 系推力矢量 x 分量
        tv = getattr(c.frames.body, 'thrust_force_vector', None)
        if tv is None:
            raise FieldError('FAIL_MISSING_FIELD:%s.thrust_force_vector' % tag)
        tva = np.asarray(tv, float)
        thrust = (tva[:n, 0] if tva.ndim == 2 else tva.ravel()[:n])
        # 逐发动机油门与推力
        props = c.energy.propulsors
        names = list(props.keys())
        if not names:
            raise FieldError('FAIL_MISSING_FIELD:%s.propulsors' % tag)
        thr_by_eng, thr_force_by_eng = {}, {}
        for pn in names:
            p = props[pn]
            th = getattr(p, 'throttle', None)
            if th is None:
                raise FieldError('FAIL_MISSING_FIELD:%s.%s.throttle' % (tag, pn))
            tha = np.asarray(th, float)
            thr_by_eng[pn] = (tha[:n, 0] if tha.ndim == 2 else tha.ravel()[:n])
            tf = getattr(p, 'thrust', None)
            if tf is not None:
                tfa = np.asarray(tf, float)
                thr_force_by_eng[pn] = (tfa[:n, 0] if tfa.ndim == 2 else tfa.ravel()[:n])
        thr_all = np.vstack([thr_by_eng[k] for k in names])
        # 逐点各发动机油门差（不是整段 min/max）
        spread_pts = thr_all.max(axis=0) - thr_all.min(axis=0)
        # G4 原生重心与转动惯量（可选：CG 开关关闭时字段为 nan，不抛错）
        cg_list, iy_list = None, None
        if FROZEN.get('enable_native_cg', False):
            cgv = getattr(c.weights.vehicle, 'global_center_of_gravity', None)
            if cgv is not None:
                cga = np.asarray(cgv, float).reshape(-1, 3)
                if cga.shape[0] >= n and np.all(np.isfinite(cga[:n])):
                    cg_list = cga[:n].tolist()
            iyv = getattr(c.weights.vehicle, 'moments_of_inertia_Iyy', None)
            if iyv is not None:
                iya = np.asarray(iyv, float).ravel()
                if iya.size >= n and np.all(np.isfinite(iya[:n])):
                    iy_list = iya[:n].tolist()
        rec = {
            'tag': tag, 'n': int(n),
            'converged': bool(getattr(s, 'converged', False)),
            't': _arr(c.frames.inertial, 'time', n, tag).tolist(),
            'alt': _arr(c.freestream, 'altitude', n, tag).tolist(),
            'tas': tas.tolist(),
            'mach': _arr(c.freestream, 'mach_number', n, tag).tolist(),
            'range': _arr(c.frames.inertial, 'position_vector', n, tag, col=0).tolist(),
            'mass': _arr(c.weights.vehicle, 'mass', n, tag).tolist(),
            'mdot': _arr(c.weights.vehicle, 'mass_rate', n, tag).tolist(),
            'cl': _arr(c.aerodynamics.coefficients.lift, 'total', n, tag).tolist(),
            'cd': _arr(c.aerodynamics.coefficients.drag, 'total', n, tag).tolist(),
            'thrust': thrust.tolist(),
            'throttle_by_engine': {k: v.tolist() for k, v in thr_by_eng.items()},
            'thrust_by_engine': {k: v.tolist() for k, v in thr_force_by_eng.items()},
            'throttle_min': float(thr_all.min()), 'throttle_max': float(thr_all.max()),
            'throttle_spread': float(spread_pts.max()),
            'engine_names': names,
            'cg': cg_list,
            'Iyy': iy_list,
        }
        out.append(rec)
    return out


def stall_margin_check(wing, recs, a):
    """真实 CL/CLmax 失速裕度（不只用 TAS 下限代理）。"""
    import importlib
    import RCAIDE
    m = importlib.import_module('RCAIDE.Library.Methods.Aerodynamics.Common.Lift.compute_max_lift_coeff')
    fcl = getattr(m, 'compute_max_lift_coeff')
    class _S:
        pass
    st = _S(); st.conditions = RCAIDE.Framework.Core.Data()
    st.conditions.freestream = RCAIDE.Framework.Core.Data()
    s = RCAIDE.Framework.Core.Data(); s.maximum_lift_coefficient_factor = 1.0
    ATM = RCAIDE.Framework.Analyses.Atmospheric.US_Standard_1976()
    rows = []
    for r in recs:
        for i in range(r['n']):
            V = r['tas'][i]
            try:
                sv = ATM.compute_values(np.array([[float(r['alt'][i])]]))
                rho = float(np.ravel(sv.density)[0])
                nu = float(np.ravel(sv.dynamic_viscosity)[0])
            except Exception:
                continue
            st.conditions.freestream.velocity = np.array([[V]])
            st.conditions.freestream.density = np.array([[rho]])
            st.conditions.freestream.dynamic_viscosity = np.array([[nu]])
            clmax, _ = fcl(st, s, a.vehicle)
            clmax = float(np.ravel(clmax)[0])
            rows.append({'tag': r['tag'], 'i': i, 'CL': r['cl'][i], 'CLmax': clmax,
                         'margin': clmax / max(1e-9, r['cl'][i])})
    if not rows:
        return None, 'FAIL_CLMAX_UNAVAILABLE'
    worst = min(rows, key=lambda z: z['margin'])
    if worst['margin'] < FROZEN['stall_margin']:
        return rows, 'STALL_MARGIN_INSUFFICIENT:%s@%d CL=%.4f CLmax=%.4f ratio=%.3f' % (
            worst['tag'], worst['i'], worst['CL'], worst['CLmax'], worst['margin'])
    return rows, None


# ---------------- 主求解 ----------------
def run_mission(x, task, af_paths):
    ns, an = build_env(x, af_paths)
    a = an['cruise']
    oew, ww, dW, struct_diag = structural_mass(a, an, x)
    tank = wing_tank_volume(a)
    cg_enabled = enable_cg_analysis(an)
    m_start = fix_mass(an, oew)
    import RCAIDE
    Seg = RCAIDE.Framework.Mission.Segments
    mission = build_mission(Seg, an['cruise'], task)
    res = mission.evaluate()
    recs = extract(res)
    w = a.vehicle.wings['main_wing']
    fuel_int = 0.0
    for r in recs:
        tt = np.asarray(r['t'], float); md = np.asarray(r['mdot'], float)
        if len(tt) > 1:
            fuel_int += float(np.sum(0.5 * (md[1:] + md[:-1]) * np.diff(tt)))
    summary = {
        'm_start': float(m_start), 'm_end': float(recs[-1]['mass'][-1]),
        'fuel_total_kg': float(recs[0]['mass'][0] - recs[-1]['mass'][-1]),
        'fuel_integral_kg': fuel_int,
        'cruise_range_km': float((next(r for r in recs if r['tag'] == 'cruise')['range'][-1]
                                  - next(r for r in recs if r['tag'] == 'cruise')['range'][0]) / 1000.0),
        'total_air_range_km': float((recs[-1]['range'][-1] - recs[0]['range'][0]) / 1000.0),
        'time_total_s': float(recs[-1]['t'][-1] - recs[0]['t'][0]),
        'converged_all': bool(all(r['converged'] for r in recs)),
        'n_mission_calls': 1,
        'structural': struct_diag,
        'tank': tank,
        'cg_native_enabled': bool(cg_enabled),
        'geom': {
            'S_ref': float(w.areas.reference), 'AR': float(w.aspect_ratio),
            'b': float(w.spans.projected), 'MAC': float(w.chords.mean_aerodynamic),
            'taper': float(w.taper), 'S_wetted': float(w.areas.wetted),
            't_c_w': float(w.thickness_to_chord),
            'ac_x': float(w.aerodynamic_center[0]),
            'LEMAC': float(getattr(w, 'LEMAC', float('nan'))),
            'seg_tc': {k: float(v.thickness_to_chord) for k, v in w.segments.items()},
            'sweep_qc_eff_deg': float(math.degrees(w.sweeps.quarter_chord)),
            'sweep_le_eff_deg': float(math.degrees(w.sweeps.leading_edge)),
        },
        'segments': [{'tag': r['tag'], 'n': r['n'], 't0': r['t'][0], 't1': r['t'][-1],
                      'alt0': r['alt'][0], 'alt1': r['alt'][-1],
                      'v0': r['tas'][0], 'v1': r['tas'][-1],
                      'mach_max': float(np.max(r['mach'])), 'mach_min': float(np.min(r['mach'])),
                      'tas_min': float(np.min(r['tas'])), 'tas_max': float(np.max(r['tas'])),
                      'mass0': r['mass'][0], 'mass1': r['mass'][-1],
                      'range0': r['range'][0], 'range1': r['range'][-1],
                      'thrust_min': float(np.min(r['thrust'])), 'thrust_max': float(np.max(r['thrust'])),
                      'throttle_min': r['throttle_min'], 'throttle_max': r['throttle_max'],
                      'throttle_spread': r['throttle_spread'],
                      'cl_max': float(np.max(r['cl'])), 'cl_min': float(np.min(r['cl'])),
                      'cd_max': float(np.max(r['cd'])),
                      'cg_start': (r['cg'][0] if r.get('cg') else None),
                      'cg_end': (r['cg'][-1] if r.get('cg') else None),
                      'cg_shift_x': ((r['cg'][-1][0] - r['cg'][0][0]) if r.get('cg') else None),
                      'Iyy_start': (r['Iyy'][0] if r.get('Iyy') else None),
                      'Iyy_end': (r['Iyy'][-1] if r.get('Iyy') else None),
                      'conv': r['converged']} for r in recs],
    }
    # G4 CG 全程迁移
    cgs = [r['cg'] for r in recs if r.get('cg')]
    if cgs:
        summary['cg_travel'] = {
            'start': cgs[0][0], 'end': cgs[-1][-1],
            'shift_x': cgs[-1][-1][0] - cgs[0][0][0],
            'shift_y': cgs[-1][-1][1] - cgs[0][0][1],
            'shift_z': cgs[-1][-1][2] - cgs[0][0][2],
        }
    return summary, recs, a


# ---------------- G6 原子账本 / 缓存（Issue #24 §1.1 可靠并发写） ----------------
import threading as _threading
_LEDGER_LOCK = _threading.Lock()


def _shard_path(base, pid=None):
    """账本分片路径：<base>.d/pid_<pid>.jsonl

    Issue #24 §1.1 要求「并发写入采用可靠锁/单写者/SQLite，避免半行及丢计数」。
    Windows 下 os.write + O_APPEND 对同一文件的多进程并发写**不保证原子**
    （实测产生过 1 个 4 字节半行）。改为**按 PID 分片**：每个进程独占一个文件，
    天然满足单写者原则，零并发冲突；汇总时按行拼接即可。
    """
    pid = pid or os.getpid()
    return os.path.join(os.path.dirname(base),
                        os.path.basename(base) + '.d',
                        'pid_%d.jsonl' % pid)


def _atomic_append(path, rec):
    """单行 JSON 追加。path 为分片文件时天然单写者；进程内再加线程锁。"""
    target = _shard_path(path) if not path.endswith('.jsonl.d') else path
    os.makedirs(os.path.dirname(target), exist_ok=True)
    line = json.dumps(rec, ensure_ascii=False, default=str) + '\n'
    data = line.encode('utf-8')
    with _LEDGER_LOCK:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)


def read_ledger(path=None, model_version=None):
    """读取账本（含所有分片），返回行列表。损坏行单独统计不抛错。"""
    path = path or LEDGER
    shard_dir = os.path.dirname(_shard_path(path))
    rows, bad = [], []
    files = []
    if os.path.isdir(shard_dir):
        files = [os.path.join(shard_dir, f) for f in sorted(os.listdir(shard_dir))
                 if f.endswith('.jsonl')]
    for fp in files:
        for i, l in enumerate(io.open(fp, encoding='utf-8', errors='replace'), 1):
            if not l.strip():
                continue
            try:
                r = json.loads(l)
            except Exception:
                bad.append({'file': os.path.basename(fp), 'line': i, 'raw': l[:120]})
                continue
            if model_version and r.get('model_version') != model_version:
                continue
            rows.append(r)
    return rows, bad


def _append_ledger(rec):
    """账本行：Issue #24 §1.1 要求缓存命中/预检拒绝/异常/重试全部可追踪。"""
    row = {}
    for k in ('request_id', 'key', 'model_version', 'outcome', 'billable',
              'solver_executed', 'cache_hit', 'n_mission_calls',
              'requested_x', 'x', 'task', 'airfoil_fingerprint',
              'valid', 'feasible', 'objective_fuel_kg', 'diagnostic_fuel_kg',
              'failure_codes', 'constraint_margins', 'wall_s'):
        if k in rec:
            row[k] = rec.get(k)
    row['ts'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    row['ts_local'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    row['pid'] = os.getpid()
    _atomic_append(LEDGER, row)


def _append_cache(rec):
    """缓存写入同样按 PID 分片，避免六臂多进程并发写坏行。"""
    _atomic_append(CACHE, rec)


def cache_lookup(key):
    """从所有缓存分片查找（含旧版单文件），后写的覆盖先写的。"""
    hits = []
    # 旧版单文件（向后兼容）
    if os.path.exists(CACHE):
        with io.open(CACHE, encoding='utf-8', errors='replace') as f:
            for line in f:
                try:
                    c = json.loads(line)
                except Exception:
                    continue
                if c.get('key') == key:
                    hits.append(c)
    # 分片目录
    shard_dir = os.path.dirname(_shard_path(CACHE))
    if os.path.isdir(shard_dir):
        for fn in sorted(os.listdir(shard_dir)):
            if not fn.endswith('.jsonl'):
                continue
            fp = os.path.join(shard_dir, fn)
            with io.open(fp, encoding='utf-8', errors='replace') as f:
                for line in f:
                    try:
                        c = json.loads(line)
                    except Exception:
                        continue
                    if c.get('key') == key:
                        hits.append(c)
    return hits[-1] if hits else None


# ---------------- 评价入口 ----------------
def _new_request_id():
    """唯一 request_id：时间戳 + pid + 随机后缀，用于账本对账（Issue #24 §1.1）。"""
    import uuid
    return '%s-%d-%s' % (time.strftime('%Y%m%dT%H%M%S'), os.getpid(), uuid.uuid4().hex[:8])


def evaluate_aircraft(x, task, use_cache=True, verbose=False):
    """单点评价入口。

    计费语义（Issue #24 §1.1）：**每次调用都计一次请求**，无论是否命中缓存。
      - request_id   唯一，用于对账
      - billable     恒 True（求解或缓存命中都消耗一次"请求"）
      - internal_mission_calls  实际跑了多少次 Mission（缓存命中为 0）
      - solver_executed  是否真的求解（缓存命中为 False）
    账本对每次请求都追加一行，缓存命中不例外。
    """
    t0 = time.time()
    rid = _new_request_id()
    rec = {'model_version': MODEL_VERSION, 'valid': False, 'feasible': False,
           'objective_fuel_kg': None, 'diagnostic_fuel_kg': None,
           'failure_codes': [], 'constraint_margins': {}, 'cache_hit': False,
           'wall_s': 0.0, 'n_mission_calls': 0,
           'request_id': rid, 'billable': True, 'solver_executed': False}
    try:
        req_x, exe_x = validate_x(x)
        exe_task = validate_task(task)
    except InputError as e:
        rec['failure_codes'] = ['INPUT_REJECTED:' + str(e)]
        rec['requested_x'] = x if isinstance(x, dict) else None
        rec['outcome'] = 'PRECHECK_REJECTED'
        rec['wall_s'] = round(time.time() - t0, 3)
        _append_ledger(rec)
        return rec
    rec['valid'] = True
    rec['requested_x'] = req_x
    rec['x'] = exe_x
    rec['task'] = exe_task
    af_paths = make_airfoils(exe_x)
    rec['airfoil_fingerprint'] = airfoil_fingerprint(af_paths)
    key = model_fingerprint(exe_x, exe_task, {'af': rec['airfoil_fingerprint']})
    rec['key'] = key
    if use_cache:
        c = cache_lookup(key)
        if c is not None:
            rec.update({k: c.get(k) for k in ('feasible', 'objective_fuel_kg', 'diagnostic_fuel_kg',
                                             'failure_codes', 'constraint_margins', 'summary')})
            rec['cache_hit'] = True
            rec['solver_executed'] = False
            rec['n_mission_calls'] = 0
            rec['outcome'] = 'CACHE_HIT'
            rec['wall_s'] = round(time.time() - t0, 3)
            # Issue #24 §1.1：缓存命中同样计费并写账本
            _append_ledger(rec)
            return rec
    rec['solver_executed'] = True
    try:
        summary, recs, a = run_mission(exe_x, exe_task, af_paths)
    except FieldError as e:
        rec['failure_codes'] = [str(e)]
        rec['outcome'] = 'FIELD_ERROR'
        rec['wall_s'] = round(time.time() - t0, 2)
        _append_ledger(rec)
        return rec
    except Exception:
        rec['failure_codes'] = ['FAIL_EXCEPTION']
        rec['traceback'] = traceback.format_exc()[-1500:]
        rec['outcome'] = 'EXCEPTION'
        rec['wall_s'] = round(time.time() - t0, 2)
        _append_ledger(rec)
        return rec

    codes, margins = [], {}
    margins['m_start_kg'] = summary['m_start']
    margins['mtow_margin_kg'] = FROZEN['mtow_kg'] - summary['m_start']
    margins['zfw_kg'] = summary['structural']['OEW'] + FROZEN['payload_kg']
    margins['mzfw_margin_kg'] = FROZEN['mzfw_kg'] - margins['zfw_kg']
    if summary['m_start'] > FROZEN['mtow_kg']:
        codes.append('MTOW_EXCEEDED(%.1f>%.1f)' % (summary['m_start'], FROZEN['mtow_kg']))
    if margins['zfw_kg'] > FROZEN['mzfw_kg']:
        codes.append('MZFW_EXCEEDED(%.1f>%.1f)' % (margins['zfw_kg'], FROZEN['mzfw_kg']))
    # G4 油箱容量
    margins['max_fuel_kg'] = summary['tank']['max_fuel_kg']
    margins['fuel_capacity_margin_kg'] = summary['tank']['max_fuel_kg'] - FROZEN['fuel_start_kg']
    if FROZEN['fuel_start_kg'] > summary['tank']['max_fuel_kg']:
        codes.append('FUEL_CAPACITY_INSUFFICIENT(%.1f>%.1f)' % (FROZEN['fuel_start_kg'], summary['tank']['max_fuel_kg']))
    # 闭合
    if not np.isfinite(summary['fuel_total_kg']):
        codes.append('NONFINITE_FUEL')
    if not summary['converged_all']:
        codes.append('NOT_CONVERGED:' + ','.join(s['tag'] for s in summary['segments'] if not s['conv']))
    rerr = summary['cruise_range_km'] - exe_task['cruise_range_km']
    margins['cruise_range_err_km'] = rerr
    if abs(rerr) > 0.005 * max(1.0, exe_task['cruise_range_km']):
        codes.append('CRUISE_RANGE_NOT_MET(%.4f)' % rerr)
    mc = summary['m_start'] - summary['m_end'] - summary['fuel_total_kg']
    margins['mass_closure_kg'] = mc
    if abs(mc) > FROZEN['tol_mass_kg']:
        codes.append('MASS_NOT_CLOSED(%.6f)' % mc)
    fd = summary['fuel_integral_kg'] - summary['fuel_total_kg']
    margins['fuel_integral_delta_kg'] = fd
    if abs(fd) > max(1.0, FROZEN['tol_fuel_rel'] * abs(summary['fuel_total_kg'])):
        codes.append('FUEL_INTEGRAL_MISMATCH(%.3f)' % fd)
    fuel_end = summary['m_end'] - (summary['structural']['OEW'] + FROZEN['payload_kg'])
    margins['fuel_end_kg'] = fuel_end
    margins['reserve_margin_kg'] = fuel_end - FROZEN['reserve_kg']
    if fuel_end < 0:
        codes.append('NEGATIVE_END_FUEL(%.1f)' % fuel_end)
    elif fuel_end < FROZEN['reserve_kg']:
        codes.append('RESERVE_NOT_MET(%.1f<%.1f)' % (fuel_end, FROZEN['reserve_kg']))
    # G5 物理
    viol = []; thr_max = -9e9; thr_min = 9e9; tr_min = 9e9; spread_max = 0.0
    for s in summary['segments']:
        if s['mach_max'] > FROZEN['max_mach']:
            viol.append('%s:MACH=%.4f' % (s['tag'], s['mach_max']))
        if s['tas_min'] < FROZEN['min_tas_ms']:
            viol.append('%s:TAS=%.2f' % (s['tag'], s['tas_min']))
        for k in ('alt0', 'alt1'):
            if s[k] < -1e-6 or s[k] > FROZEN['max_alt_m']:
                viol.append('%s:%s=%.1f' % (s['tag'], k, s[k]))
        thr_max = max(thr_max, s['throttle_max']); thr_min = min(thr_min, s['throttle_min'])
        tr_min = min(tr_min, s['thrust_min']); spread_max = max(spread_max, s['throttle_spread'])
    margins['throttle_max'] = float(thr_max); margins['throttle_min'] = float(thr_min)
    margins['thrust_min_n'] = float(tr_min); margins['throttle_spread_max'] = float(spread_max)
    if thr_max > 1.0 + 1e-9:
        codes.append('THROTTLE_OVER(%.4f)' % thr_max)
    if thr_min < -1e-9:
        codes.append('THROTTLE_NEG(%.4f)' % thr_min)
    if tr_min < 0.0:
        codes.append('NEGATIVE_THRUST(%.2f)' % tr_min)
    if spread_max > 0.05:
        codes.append('ENGINE_THROTTLE_MISMATCH(%.4f)' % spread_max)
    if viol:
        codes.append('ENVELOPE:' + ';'.join(viol[:4]))
    for r in recs:
        if np.any(np.diff(np.asarray(r['mass'], float)) > 1e-6):
            codes.append('FUEL_NOT_MONOTONE:%s' % r['tag']); break
    # 段间连续性
    for i in range(1, len(recs)):
        p, q = recs[i-1], recs[i]
        if abs(q['t'][0] - p['t'][-1]) > 1e-6:
            codes.append('SEAM_TIME:%s->%s' % (p['tag'], q['tag']))
        if abs(q['mass'][0] - p['mass'][-1]) > 1e-3:
            codes.append('SEAM_MASS:%s->%s' % (p['tag'], q['tag']))
        if abs(q['alt'][0] - p['alt'][-1]) > 1e-3:
            codes.append('SEAM_ALT:%s->%s' % (p['tag'], q['tag']))
    # 失速裕度
    try:
        rows, err = stall_margin_check(a.vehicle.wings['main_wing'], recs, a)
        if err:
            codes.append(err)
        if rows:
            worst = min(rows, key=lambda z: z['margin'])
            margins['stall_margin_worst'] = worst['margin']
            margins['stall_worst_seg'] = worst['tag']
            margins['clmax_at_worst'] = worst['CLmax']
    except Exception:
        codes.append('FAIL_STALL_CHECK')

    rec.update({
        'feasible': len(codes) == 0,
        'failure_codes': codes,
        'constraint_margins': margins,
        'summary': summary,
        'n_mission_calls': summary['n_mission_calls'],
    })
    rec['diagnostic_fuel_kg'] = float(summary['fuel_total_kg'])
    rec['objective_fuel_kg'] = float(summary['fuel_total_kg']) if len(codes) == 0 else None
    rec['wall_s'] = round(time.time() - t0, 2)
    rec['outcome'] = 'SOLVED'
    _append_ledger(rec)
    if use_cache:
        _append_cache(rec)
    if verbose:
        print('[g2] %s feasible=%s obj=%s diag=%s wall=%.1fs %s' % (
            key, rec['feasible'], rec['objective_fuel_kg'], rec['diagnostic_fuel_kg'],
            rec['wall_s'], ','.join(codes)[:90] or 'OK'), flush=True)
    return rec


# ---------------- CLI / 自检 ----------------
def selftest():
    print('=== G2 评价器自检 ===', flush=True)
    print('model_version =', MODEL_VERSION, flush=True)
    os.chdir(WORK)
    print(chr(10) + '--- A 输入校验（G1 严格模式）---', flush=True)
    for label, xx, tt in [
        ('越界 x5', dict(X0, x5=40.0), TASK_MATRIX['D01']),
        ('缺维', {k: v for k, v in X0.items() if k != 'x3'}, TASK_MATRIX['D01']),
        ('NaN', dict(X0, x1=float('nan')), TASK_MATRIX['D01']),
        ('legacy range_km', X0, {'range_km': 500.0, 'mach': 0.765}),
        ('缺 cruise_mach', X0, {'cruise_range_km': 500.0}),
    ]:
        r = evaluate_aircraft(xx, tt, use_cache=False)
        print('  %-20s valid=%s codes=%s' % (label, r['valid'], r['failure_codes']), flush=True)

    print(chr(10) + '--- B 正常点 D01 ---', flush=True)
    r = evaluate_aircraft(X0, TASK_MATRIX['D01'], use_cache=True, verbose=True)
    if 'summary' in r:
        s = r['summary']
        print('  任务      : cruise_range_km=%.1f  cruise_mach=%.3f' % (
            r['task']['cruise_range_km'], r['task']['cruise_mach']))
        print('  巡航段实飞: %.4f km（目标 %.1f）' % (s['cruise_range_km'], r['task']['cruise_range_km']))
        print('  总空中航程: %.4f km' % s['total_air_range_km'])
        print('  结构      : W_wing=%.1f kg (x0 %.1f) dW=%+.2f kg -> OEW=%.1f kg' % (
            s['structural']['W_wing_x'], s['structural']['W_wing_x0'],
            s['structural']['delta_W_wing'], s['structural']['OEW']))
        print('  油箱      : net=%.4f m3 -> max_fuel=%.1f kg (需 %.0f kg)' % (
            s['tank']['net_volume_m3'], s['tank']['max_fuel_kg'], FROZEN['fuel_start_kg']))
        print('  质量      : m_start=%.1f m_end=%.1f fuel=%.3f' % (s['m_start'], s['m_end'], s['fuel_total_kg']))
        print('  几何      : S=%.4f AR=%.4f MAC=%.4f' % (s['geom']['S_ref'], s['geom']['AR'], s['geom']['MAC']))
        print('  约束      : %s' % json.dumps(r['constraint_margins'], ensure_ascii=False)[:600])
        for seg in s['segments']:
            print('    %-10s conv=%s thr=[%.3f,%.3f] spread=%.4f Mmax=%.4f Vmin=%.1f Tmin=%.0f CLmax=%.3f' % (
                seg['tag'], seg['conv'], seg['throttle_min'], seg['throttle_max'],
                seg['throttle_spread'], seg['mach_max'], seg['tas_min'],
                seg['thrust_min'], seg['cl_max']))
    print(chr(10) + '--- C 敏感点：x5 展长 35.5 m（上界 36，历史曾判不可行）---', flush=True)
    x2 = dict(X0); x2['x5'] = 35.5
    r2 = evaluate_aircraft(x2, TASK_MATRIX['D01'], use_cache=False, verbose=True)
    if 'summary' in r2:
        s2 = r2['summary']
        print('  dW_wing=%+.2f kg -> OEW=%.1f kg ; max_fuel=%.1f kg' % (
            s2['structural']['delta_W_wing'], s2['structural']['OEW'], s2['tank']['max_fuel_kg']))
        if r['objective_fuel_kg'] and r2['diagnostic_fuel_kg']:
            print('  diag fuel = %.3f kg (基准 %.3f, %+.3f%%)' % (
                r2['diagnostic_fuel_kg'], r['objective_fuel_kg'],
                100*(r2['diagnostic_fuel_kg'] - r['objective_fuel_kg'])/r['objective_fuel_kg']))
    print(chr(10) + '--- D 敏感点：x13 内翼厚度缩放 k=0.90（保弯度）---', flush=True)
    x3 = dict(X0); x3['x13'] = 0.90
    r3 = evaluate_aircraft(x3, TASK_MATRIX['D01'], use_cache=False, verbose=True)
    if 'summary' in r3:
        s3 = r3['summary']
        print('  seg_tc=%s' % json.dumps(s3['geom']['seg_tc']))
        print('  dW_wing=%+.2f kg ; max_fuel=%.1f kg' % (
            s3['structural']['delta_W_wing'], s3['tank']['max_fuel_kg']))
    print(chr(10) + '--- E 缓存命中（重复同一请求）---', flush=True)
    r4 = evaluate_aircraft(X0, TASK_MATRIX['D01'], use_cache=True, verbose=True)
