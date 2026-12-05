# -*- coding: utf-8 -*-
"""B2: 逐段求解器状态提取（收敛标志/迭代数/残差范数/油门/推力/控制变量）。"""
import io, pickle, json
import numpy as np
HERE = r'D:/RCAIDE/research/boeing737_official'
def nav(c, dotted):
    cur = c
    for p in dotted.split('.'):
        cur = cur[p]
    return cur
for name, pkl in [('official','official_results.pkl'), ('official_run2','official_results_run2.pkl')]:
    res = pickle.load(open(HERE+'/'+pkl,'rb'))
    rows = []
    for tag, s in res.segments.items():
        r = {'tag': tag}
        try:
            sol = s.state.numerics.solver
            r['converged'] = bool(np.asarray(sol.converged).ravel()[0]) if hasattr(sol,'converged') else None
            for k in ['iterations','max_iter','n_iter']:
                if hasattr(sol, k): r[k] = float(np.asarray(getattr(sol,k)).ravel()[0])
            if hasattr(sol,'residuals'):
                try: r['residual_norm'] = float(np.max(np.abs(np.asarray(sol.residuals, dtype=float))))
                except Exception: pass
        except Exception as e:
            r['solver_err'] = str(e)
        for key, path in [('throttle','assigned_control_variables.throttle.active'),
                          ('elapsed_active','assigned_control_variables.elapsed_time.active'),
                          ('ground_v_active','assigned_control_variables.ground_velocity.active')]:
            try: r[key] = bool(np.asarray(nav(s.state, path)).ravel()[0])
            except Exception: r[key] = None
        try:
            th = np.asarray(s.state.conditions.energy.throttle, dtype=float).ravel()
            r['throttle_vals'] = [round(float(x),6) for x in th[:3]]
        except Exception: r['throttle_vals'] = None
        try:
            tf = np.asarray(s.state.conditions.frames.body.thrust_force_vector, dtype=float)
            r['thrust_x_range'] = [round(float(tf[:,0].min()),1), round(float(tf[:,0].max()),1)]
        except Exception: r['thrust_x_range'] = None
        try:
            r['unknowns_keys'] = sorted(list(s.state.unknowns.keys()))
        except Exception: r['unknowns_keys'] = None
        try:
            r['residuals_keys'] = sorted(list(s.state.residuals.keys()))
        except Exception: r['residuals_keys'] = None
        rows.append(r)
    json.dump(rows, io.open(HERE+'/b2_solver_state_%s.json'%name,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('===', name, len(rows))
    for r in rows:
        print(r['tag'], 'conv=', r.get('converged'), 'iters=', r.get('iterations'), 'res=', r.get('residual_norm'),
              'thr_act=', r.get('throttle'), 'thr_vals=', r.get('throttle_vals'), 'thrust=', r.get('thrust_x_range'))
    print('unknowns of last seg:', rows[-1]['unknowns_keys'])
    print('residuals of last seg:', rows[-1]['residuals_keys'])
