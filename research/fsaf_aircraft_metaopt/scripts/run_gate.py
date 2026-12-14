# -*- coding: utf-8 -*-
"""P0 停机门禁（Issue #25 §0）。

任何正式实验入口在启动前必须调用 require_go()。
门禁文件存在且内容为 PASS 才放行；否则抛异常。

用法：
    from run_gate import require_go
    require_go('run_parallel_arms')     # 无 GO 直接抛错退出

解除 STOP 的唯一方式：上游对 FSAF-GO（F0–F8）签字后，
把本文件旁的 STOP 文件改为 GO 并写入签字回执 URL。
"""
import os, io, sys, json, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
GATE_FILE = os.path.join(ROOT, 'results', 'RUN_GATE.json')


class GateClosed(Exception):
    pass


def gate_state():
    if not os.path.exists(GATE_FILE):
        return {'state': 'CLOSED', 'reason': '门禁文件不存在，默认禁止运行'}
    try:
        return json.load(io.open(GATE_FILE, encoding='utf-8'))
    except Exception as e:
        return {'state': 'CLOSED', 'reason': '门禁文件损坏: %s' % e}


def require_go(who):
    st = gate_state()
    if st.get('state') != 'GO':
        msg = (
            '\n' + '=' * 72 + '\n'
            '[RUN GATE CLOSED] 拒绝启动: %s\n'
            '  原因: %s\n'
            '  Issue #25 已对 #24 全部正式实验下达 P0 停机令。\n'
            '  解除条件: FSAF-GO（F0-F8）全部 PASS 且上游签字。\n'
            '  门禁文件: %s\n' % (who, st.get('reason', '未知'), GATE_FILE)
            + '=' * 72 + '\n')
        sys.stderr.write(msg)
        raise GateClosed(msg)
    sys.stderr.write('[RUN GATE] %s 放行（GO by %s at %s）\n' % (
        who, st.get('approved_by'), st.get('approved_at')))
    return True


def close_gate(reason, closed_by='lead'):
    os.makedirs(os.path.dirname(GATE_FILE), exist_ok=True)
    io.open(GATE_FILE, 'w', encoding='utf-8').write(json.dumps({
        'state': 'CLOSED',
        'reason': reason,
        'closed_by': closed_by,
        'closed_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'issue': 25,
    }, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'close':
        close_gate(sys.argv[2] if len(sys.argv) > 2 else 'P0 停机令（Issue #25）')
        print('门禁已关闭')
    print(json.dumps(gate_state(), ensure_ascii=False, indent=1))
