# -*- coding: utf-8 -*-
"""F8 专用白名单门禁（Issue #25 R4）。

P2 全局 RUN_GATE 保持 CLOSED；仅放行 F8 修复验证批次：
  - 任务：D01 / D02
  - 预算：B=64
  - 臂：M01-M06
其他任何组合一律拒绝。
"""
import os, io, sys, json, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
WL_FILE = os.path.join(ROOT, 'results', 'F8_WHITELIST.json')

ALLOWED_TASKS = {'D01', 'D02'}
ALLOWED_B = {64}
ALLOWED_ARMS = {'M01', 'M02', 'M03', 'M04', 'M05', 'M06'}


class NotWhitelisted(Exception):
    pass


def load_wl():
    if not os.path.exists(WL_FILE):
        return {'state': 'CLOSED', 'reason': '白名单文件不存在'}
    try:
        return json.load(io.open(WL_FILE, encoding='utf-8'))
    except Exception as e:
        return {'state': 'CLOSED', 'reason': '白名单损坏: %s' % e}


def require_f8(task, B, arms):
    """F8 白名单校验。不通过直接抛错。"""
    wl = load_wl()
    if wl.get('state') != 'OPEN':
        raise NotWhitelisted(
            'F8 白名单未开启：%s' % wl.get('reason', '未知'))
    if task not in ALLOWED_TASKS:
        raise NotWhitelisted(
            'F8 只允许任务 %s，拒绝 %s' % (sorted(ALLOWED_TASKS), task))
    if int(B) not in ALLOWED_B:
        raise NotWhitelisted(
            'F8 只允许 B=%s，拒绝 %d' % (sorted(ALLOWED_B), int(B)))
    bad = [a for a in arms if a not in ALLOWED_ARMS]
    if bad:
        raise NotWhitelisted('未知臂: %s' % bad)
    sys.stderr.write('[F8 WHITELIST] 放行 task=%s B=%d arms=%s\n' % (
        task, B, ','.join(arms)))
    return True


def open_whitelist(note):
    os.makedirs(os.path.dirname(WL_FILE), exist_ok=True)
    io.open(WL_FILE, 'w', encoding='utf-8').write(json.dumps({
        'state': 'OPEN', 'issue': 25, 'scope': 'F8 fix-verification only',
        'allowed_tasks': sorted(ALLOWED_TASKS),
        'allowed_B': sorted(ALLOWED_B),
        'allowed_arms': sorted(ALLOWED_ARMS),
        'note': note,
        'opened_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'p2_gate': 'CLOSED (unchanged)',
    }, ensure_ascii=False, indent=1))


def close_whitelist(reason):
    os.makedirs(os.path.dirname(WL_FILE), exist_ok=True)
    io.open(WL_FILE, 'w', encoding='utf-8').write(json.dumps({
        'state': 'CLOSED', 'reason': reason,
        'closed_at': time.strftime('%Y-%m-%dT%H:%M:%S')
    }, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'open':
        open_whitelist(sys.argv[2] if len(sys.argv) > 2 else 'F8 fix verification')
        print('白名单已开启')
    elif len(sys.argv) > 1 and sys.argv[1] == 'close':
        close_whitelist(sys.argv[2] if len(sys.argv) > 2 else 'closed')
        print('白名单已关闭')
    print(json.dumps(load_wl(), ensure_ascii=False, indent=1))