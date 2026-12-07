# -*- coding: utf-8 -*-
'''A3 可调用评价接口：单配置 -> 五段式返回（valid / feasible / 目标油耗 / 约束裕度 / 失败码 + 耗时 + 调用账本）。

用法：
  python a_eval.py --config cfg.json           # JSON 配置 -> JSON 结果
  python a_eval.py --payload 17000 --fuel 15000 --range 926 --alt 10668 --mach 0.785 --climb-factor 1.0
  python a_eval.py --batch cfgs.json --out out/a_eval_batch.json

作为库：
  from a_eval import evaluate
  r = evaluate({'payload_kg':17000, ...})
'''
import argparse, json, os, sys, time, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
OUTD = os.path.join(HERE, 'out')
LEDGER = os.path.join(OUTD, 'a_eval_ledger.jsonl')

BASE = dict(payload_kg=17000.0, fuel_start_kg=15000.0, range_km=926.0,
            cruise_alt_m=10668.0, cruise_mach=0.785, climb_factor=1.0,
            oew_kg=41413.0, max_fuel=20897.0, mtow=79016.0, mzfw=62731.0,
            h0=0.0, v0=125.0, hf=1500.0, vf=145.0)

ENVELOPE = dict(altitude=(-1e-6, 12500.0), mach=(0.0, 0.85), tas=(90.0, 280.0))
LIMITS = dict(throttle=(0.0, 1.0), thrust_min_n=-1.0, n_rev_max=2)


def _validate(cfg):
    '输入合法性检查（valid）。返回 (ok, errors, warnings)'
    errs, warns = [], []
    need = ('payload_kg', 'fuel_start_kg', 'range_km', 'cruise_alt_m', 'cruise_mach')
    for k in need:
        if k not in cfg:
            errs.append('MISSING_FIELD:%s' % k)
    if errs:
        return False, errs, warns
    p, f = float(cfg['payload_kg']), float(cfg['fuel_start_kg'])
    rng, alt = float(cfg['range_km']), float(cfg['cruise_alt_m'])
    mach = float(cfg['cruise_mach'])
    oew = float(cfg.get('oew_kg', BASE['oew_kg']))
    mf = float(cfg.get('max_fuel', BASE['max_fuel']))
    mtow = float(cfg.get('mtow', BASE['mtow']))
    mzfw = float(cfg.get('mzfw', BASE['mzfw']))
    if p < 0: errs.append('NEGATIVE_PAYLOAD')
    if f <= 0: errs.append('NONPOSITIVE_FUEL')
    if f > mf:
        errs.append('FUEL_EXCEEDS_MAX_FUEL(%.3f>%.3f)' % (f, mf))
    if rng <= 0: errs.append('NONPOSITIVE_RANGE')
    if not (ENVELOPE['altitude'][0] < alt < ENVELOPE['altitude'][1]):
        errs.append('ALTITUDE_OUT_OF_ENVELOPE(%.1f)' % alt)
    if not (ENVELOPE['mach'][0] < mach <= ENVELOPE['mach'][1]):
        errs.append('MACH_OUT_OF_ENVELOPE(%.4f)' % mach)
    mt = oew + p + f
    if mt > mtow:
        errs.append('MTOW_EXCEEDED(%.3f>%.3f)' % (mt, mtow))
    if oew + p > mzfw:
        errs.append('MZFW_EXCEEDED(%.3f>%.3f)' % (oew + p, mzfw))
    if f < 1.02 * rng * 2.9:
        warns.append('FUEL_MAY_BE_INSUFFICIENT(%.1f<%.1f)' % (f, 1.02 * rng * 2.9))
    return (len(errs) == 0), errs, warns


def _margins(summary):
    '从 summary 抽约束裕度（正=有余量，负=越界）'
    segs = summary['segments']
    thr_max = max(s['throttle_max'] for s in segs)
    thr_min = min(s['throttle_min'] for s in segs)
    tr_min = min(s['thrust_min'] for s in segs)
    rej = []
    for s in segs:
        for key in ('alt0', 'alt1'):
            v = s[key]
            if v < ENVELOPE['altitude'][0] or v > ENVELOPE['altitude'][1]:
                rej.append('%s:%s=%.2f' % (s['tag'], key, v))
        if s['mach_max'] > ENVELOPE['mach'][1]:
            rej.append('%s:mach_max=%.4f' % (s['tag'], s['mach_max']))
        for key in ('v0', 'v1'):
            v = s[key]
            if v < ENVELOPE['tas'][0] or v > ENVELOPE['tas'][1]:
                rej.append('%s:%s=%.2f' % (s['tag'], key, v))
    m = {
        'payload_kg': summary['cfg']['payload_kg'],
        'fuel_start_kg': summary['cfg']['fuel_start_kg'],
        'm_start_kg': summary['m_start'],
        'mtow_margin_kg': summary['cfg']['mtow'] - summary['m_start'],
        'fuel_capacity_margin_kg': summary['cfg']['max_fuel'] - summary['cfg']['fuel_start_kg'],
        'end_fuel_kg': summary['m_end'] - (summary['cfg']['oew_kg'] + summary['cfg']['payload_kg']),
        'throttle_max': thr_max,
        'throttle_min': thr_min,
        'throttle_margin_upper': LIMITS['throttle'][1] - thr_max,
        'throttle_margin_lower': thr_min - LIMITS['throttle'][0],
        'thrust_min_n': tr_min,
        'n_rev_max': max(s['n_rev'] for s in segs),
        'range_err_km': summary['range_km'] - summary['cfg']['range_km'],
        'envelope_violations': rej,
    }
    return m


def _feasible(summary, marg):
    '物理可行性判定五条（Issue #21 A3）：返回 (ok, codes)'
    codes = []
    if not summary['converged_all']:
        codes.append('NOT_CONVERGED')
    if abs(marg['range_err_km']) > 0.005 * summary['cfg']['range_km']:
        codes.append('RANGE_NOT_MET(%.4f)' % marg['range_err_km'])
    if marg['throttle_max'] > LIMITS['throttle'][1] + 1e-9:
        codes.append('THROTTLE_OVER(%.4f)' % marg['throttle_max'])
    if marg['throttle_min'] < LIMITS['throttle'][0] - 1e-9:
        codes.append('THROTTLE_NEG(%.4f)' % marg['throttle_min'])
    if marg['thrust_min_n'] < LIMITS['thrust_min_n']:
        codes.append('NEGATIVE_THRUST(%.2f)' % marg['thrust_min_n'])
    if marg['n_rev_max'] > LIMITS['n_rev_max']:
        codes.append('SPEED_THRASHING(%d)' % marg['n_rev_max'])
    if marg['envelope_violations']:
        codes.append('ENVELOPE:' + ';'.join(marg['envelope_violations'][:4]))
    if marg['end_fuel_kg'] < 0:
        codes.append('NEGATIVE_END_FUEL(%.1f)' % marg['end_fuel_kg'])
    return (len(codes) == 0), codes


def _ledger_append(rec):
    try:
        os.makedirs(OUTD, exist_ok=True)
        with open(LEDGER, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + chr(10))
    except Exception:
        pass


def evaluate(cfg, tag=None, quiet=True):
    '评价一个配置。返回 A3 契约字典。'
    import a3_matrix as A
    cfg = dict(BASE, **{k: v for k, v in cfg.items() if v is not None})
    ok_in, errs, warns = _validate(cfg)
    if not ok_in:
        rec = {'tag': tag, 'valid': False, 'feasible': False,
               'objective_fuel_kg': None, 'failure_codes': errs,
               'warnings': warns, 'wall_s': 0.0, 'config': cfg}
        _ledger_append(dict(rec, ts=datetime.datetime.now().isoformat(timespec='seconds')))
        return rec
    t0 = time.time()
    ns, an, Seg = A.init_env()
    r = A.run_case(cfg, ns, an, Seg, tag or 'case')
    wall = time.time() - t0
    s = r['summary']
    marg = _margins(s)
    ok_f, codes = _feasible(s, marg)
    rec = {
        'tag': tag,
        'valid': True,
        'feasible': bool(ok_f),
        'objective_fuel_kg': s['fuel_total_kg'],
        'fuel_book_kg': s['m_start'] - s['m_end'],
        'range_km': s['range_km'],
        'time_total_s': s['time_total_s'],
        'cruise_km_used': s['cruise_km_used'],
        'n_range_iter': s['n_range_iter'],
        'constraint_margins': marg,
        'failure_codes': codes,
        'warnings': warns,
        'wall_s': round(wall, 2),
        'config': cfg,
        'segments': s['segments'],
    }
    _ledger_append({k: rec[k] for k in ('tag', 'valid', 'feasible', 'objective_fuel_kg',
                                        'failure_codes', 'wall_s')} |
                   {'ts': datetime.datetime.now().isoformat(timespec='seconds')})
    if not quiet:
        print('[a_eval] %s valid=%s feasible=%s fuel=%.3f kg wall=%.1fs %s'
              % (tag, rec['valid'], rec['feasible'], rec['objective_fuel_kg'] or -1,
                 rec['wall_s'], ','.join(codes) if codes else 'OK'))
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=None, help='单个配置 JSON 文件')
    ap.add_argument('--batch', default=None, help='批量配置 JSON（list 或 {tag:cfg}）')
    ap.add_argument('--out', default=None)
    ap.add_argument('--payload', type=float, default=None)
    ap.add_argument('--fuel', type=float, default=None)
    ap.add_argument('--range', type=float, default=None)
    ap.add_argument('--alt', type=float, default=None)
    ap.add_argument('--mach', type=float, default=None)
    ap.add_argument('--climb-factor', type=float, default=None)
    a = ap.parse_args()
    # a2_mission.build_vehicle() 会 os.chdir(WORK)，相对 --out 会落到 WORK 下 => 先绝对化
    if a.out and not os.path.isabs(a.out):
        a.out = os.path.abspath(os.path.join(HERE, a.out))
    if a.config and not os.path.isabs(a.config):
        a.config = os.path.abspath(os.path.join(HERE, a.config))
    if a.batch and not os.path.isabs(a.batch):
        a.batch = os.path.abspath(os.path.join(HERE, a.batch))
    if a.batch:
        items = json.load(open(a.batch, encoding='utf-8'))
        if isinstance(items, dict):
            items = [dict(v, _tag=k) for k, v in items.items()]
        out = []
        for cfg in items:
            tag = cfg.pop('_tag', None)
            out.append(evaluate(cfg, tag=tag, quiet=False))
        p = a.out or os.path.join(OUTD, 'a_eval_batch.json')
        os.makedirs(os.path.dirname(p), exist_ok=True)
        json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print('[a_eval] wrote %s (%d cases)' % (p, len(out)))
        return 0
    cfg = {}
    if a.config:
        cfg = json.load(open(a.config, encoding='utf-8'))
    mp = {'payload_kg': a.payload, 'fuel_start_kg': a.fuel, 'range_km': a.range,
          'cruise_alt_m': a.alt, 'cruise_mach': a.mach, 'climb_factor': a.climb_factor}
    cfg.update({k: v for k, v in mp.items() if v is not None})
    rec = evaluate(cfg, tag=a.config or 'cli', quiet=False)
    p = a.out or os.path.join(OUTD, 'a_eval_last.json')
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(rec, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[a_eval] wrote %s' % p)
    return 0 if rec['feasible'] else 2


if __name__ == '__main__':
    sys.exit(main())