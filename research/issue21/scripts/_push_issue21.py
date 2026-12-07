# -*- coding: utf-8 -*-
"""创建并维护 Issue #21 分支 research/airborne-mission-fsaf-benchmark；复用 #20 的推送逻辑。"""
import base64, io, json, os, sys, time, urllib.request, urllib.error

ROOT = r'D:/RCAIDE'
REPO = 'QingYangJin/RCAIDE_Supersonic'
BRANCH = 'research/airborne-mission-fsaf-benchmark'
BASE = 'ec65e5a9a723bc52df8075a395fcaf9e0fd0fc2b'

def tok():
    s = io.open(r'C:/Users/pc/.dsh/.credentials.yaml', encoding='utf-8', errors='replace').read()
    for line in s.splitlines():
        if line.strip().startswith('GITHUB_TOKEN:'):
            return line.strip().split(':', 1)[1].strip()

H = {'Authorization': 'token ' + tok(), 'User-Agent': 'dsh',
     'Accept': 'application/vnd.github+json', 'Content-Type': 'application/json'}
API = 'https://api.github.com/repos/' + REPO

def call(method, url, payload=None, tries=4):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    last = ('EXC', 'none')
    for k in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=H, method=method)
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read().decode('utf-8') or '{}')
        except urllib.error.HTTPError as e:
            body = e.read().decode('utf-8', 'replace')[:400]
            if e.code in (401, 403, 404, 409, 422):
                return e.code, body
            last = (e.code, body)
        except Exception as e:
            last = ('EXC', repr(e)[:200])
        time.sleep(2 + 3 * k)
    return last[0], last[1]

def ensure_branch():
    st, br = call('GET', API + '/branches/' + BRANCH)
    if st == 200:
        print('[branch] exists', BRANCH, br['commit']['sha'][:10])
        return br['commit']['sha']
    st2, ref = call('POST', API + '/git/refs', {'ref': 'refs/heads/' + BRANCH, 'sha': BASE})
    print('[branch] create', st2, str(ref)[:200])
    assert st2 in (200, 201), (st2, ref)
    return BASE

def push_list(list_path, default_branch=None):
    br = default_branch or BRANCH
    lp = list_path if os.path.isabs(list_path) else os.path.join(r'D:/RCAIDE/research', list_path)
    FILES = json.load(io.open(lp, encoding='utf-8'))
    print('[push] list', lp, len(FILES), 'files ->', br)
    remote = {}
    st, tree = call('GET', API + '/git/trees/' + br + '?recursive=1')
    if st == 200:
        for it in tree.get('tree', []):
            if it['type'] == 'blob':
                remote[it['path']] = (it['sha'], it['size'])
    ok = skip = fail = 0; fails = []; t0 = time.time()
    for src, dst in FILES:
        p = os.path.join(ROOT, src)
        if not os.path.exists(p):
            print('[push] MISSING', src); fails.append((src, 'missing')); fail += 1; continue
        raw = open(p, 'rb').read()
        if dst in remote and remote[dst][1] == len(raw):
            skip += 1; continue
        payload = {'message': 'issue #21: ' + os.path.basename(dst), 'content': base64.b64encode(raw).decode('ascii'), 'branch': br}
        if dst in remote:
            payload['sha'] = remote[dst][0]
        st2, resp = call('PUT', API + '/contents/' + dst, payload)
        if st2 in (200, 201):
            ok += 1; print('[push] OK %8d B %s' % (len(raw), dst))
        else:
            fail += 1; fails.append((dst, st2, str(resp)[:160])); print('[push] FAIL', st2, dst, str(resp)[:160])
    print('[push] ---- ok=%d skip=%d fail=%d elapsed=%.1fs' % (ok, skip, fail, time.time() - t0))
    for f in fails:
        print('[push] FAILED:', f)
    return ok, skip, fail

def verify():
    st, br = call('GET', API + '/branches/' + BRANCH)
    if st != 200:
        print('[verify] branch missing', st, br); return
    head = br['commit']['sha']
    st2, tree = call('GET', API + '/git/trees/' + BRANCH + '?recursive=1')
    blobs = [it for it in tree.get('tree', []) if it['type'] == 'blob']
    tot = sum(it['size'] for it in blobs)
    n21 = sum(1 for it in blobs if it['path'].startswith('research/issue21/') or it['path'].startswith('research/airborne_mission/') or it['path'].startswith('research/fsaf_benchmark_extended/'))
    print('[verify] head=%s files=%d bytes=%d issue21files=%d truncated=%s' % (head, len(blobs), tot, n21, tree.get('truncated')))

if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'ensure'
    if cmd == 'ensure':
        ensure_branch()
    elif cmd == 'push':
        ensure_branch()
        push_list(sys.argv[2])
    elif cmd == 'verify':
        verify()