import os, time, subprocess, io, datetime
H = 'D:/RCAIDE/research/fsaf_reproduction'
RES = 'D:/RCAIDE/research'
PY = os.path.join(H, 'env2', 'Scripts', 'python.exe')
MARK = os.path.join(H, 'out', '.b_final_pushed')
DONE = os.path.join(H, 'out', '.b2_receipt_published')
LOG = os.path.join(H, '_b2_receipt_publish.log')
MAXH = float(os.environ.get('BRP_HOURS', '120'))

def log(m):
    line = '[%s] %s' % (datetime.datetime.now().strftime('%H:%M:%S'), m)
    print(line, flush=True)
    with io.open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + chr(10))

def run(args, cwd, tag):
    lg = os.path.join(H, '_brp_%s.log' % tag)
    with io.open(lg, 'w', encoding='utf-8') as f:
        p = subprocess.run(args, cwd=cwd, stdout=f, stderr=subprocess.STDOUT,
                           env=dict(os.environ, PYTHONIOENCODING='utf-8'))
    log('%s rc=%d' % (tag, p.returncode))
    return p.returncode

t0 = time.time()
if os.path.exists(DONE):
    log('already published, exit')
    raise SystemExit(0)
log('waiting for .b_final_pushed')
while not os.path.exists(MARK):
    if time.time() - t0 > MAXH * 3600:
        log('timeout'); raise SystemExit(2)
    time.sleep(120)
log('marker found, regenerating receipt')
time.sleep(20)
rc = run([PY, '-u', os.path.join(H, 'mk_b2_receipt.py')], H, 'receipt')
body = os.path.join(RES, '_issue21_b2_final.md')
if not os.path.exists(body):
    log('receipt missing, abort'); raise SystemExit(3)
rc2 = run([PY, '-u', os.path.join(RES, '_ghpost21.py'), body], RES, 'post')
if rc2 == 0:
    io.open(DONE, 'w', encoding='utf-8').write(datetime.datetime.now().isoformat())
    log('published OK')
else:
    log('post failed rc=%d' % rc2)