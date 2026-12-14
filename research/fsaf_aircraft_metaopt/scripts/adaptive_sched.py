# -*- coding: utf-8 -*-
"""自适应并发调度器（Issue #26 §3.2）。

核心：不固定并发档位，运行时按实测内存/CPU 动态调整。

关键约束：
  - 只影响后续任务的空闲槽位，不杀正在执行的健康求解
  - 每 30–60 s 采样一次，用 5–10 分钟稳定窗口决策，不频繁抖动
  - 可用 RAM < 安全余量则停止新增
  - 可用 RAM < 3GB 持续 5min、磁盘 < 20GB、连续 5 次异常 -> 暂停
  - 记录监控 CSV 供事后审计
"""
import os, io, sys, json, time, ctypes, csv


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                ('ullTotalPageFile', ctypes.c_ulonglong),
                ('ullAvailPageFile', ctypes.c_ulonglong),
                ('ullTotalVirtual', ctypes.c_ulonglong),
                ('ullAvailVirtual', ctypes.c_ulonglong),
                ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]

GB = 1024.0 ** 3


def mem_snapshot():
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return {
        'avail_phys_gb': m.ullAvailPhys / GB,
        'total_phys_gb': m.ullTotalPhys / GB,
        'load_pct': int(m.dwMemoryLoad),
        'avail_commit_gb': m.ullAvailPageFile / GB,
    }


def cpu_snapshot():
    """返回 (瞬时 CPU 使用率 %, 逻辑核数)。用两次采样差分。"""
    try:
        import ctypes as C
        class FILETIME(C.Structure):
            _fields_ = [('dwLowDateTime', C.c_ulong), ('dwHighDateTime', C.c_ulong)]
        def ft2int(ft):
            return (ft.dwHighDateTime << 32) | ft.dwLowDateTime
        idle1, kern1, user1 = FILETIME(), FILETIME(), FILETIME()
        C.windll.kernel32.GetSystemTimes(C.byref(idle1), C.byref(kern1), C.byref(user1))
        time.sleep(0.5)
        idle2, kern2, user2 = FILETIME(), FILETIME(), FILETIME()
        C.windll.kernel32.GetSystemTimes(C.byref(idle2), C.byref(kern2), C.byref(user2))
        i = ft2int(idle2) - ft2int(idle1)
        k = ft2int(kern2) - ft2int(kern1)
        u = ft2int(user2) - ft2int(user1)
        total = k + u
        usage = 100.0 * (total - i) / total if total > 0 else 0.0
        return usage, os.cpu_count() or 1
    except Exception:
        return -1.0, os.cpu_count() or 1


def disk_free_gb(path):
    try:
        import shutil
        return shutil.disk_usage(path).free / GB
    except Exception:
        return -1.0


class AdaptiveScheduler(object):
    """按实测资源决定并发档位。

    min_margin_gb: 内存安全余量下限，默认 max(4, 总RAM*0.20)
    per_worker_gb: 单 worker 峰值内存估计（实测标定）
    """

    def __init__(self, outdir, per_worker_gb=1.5, min_margin_gb=None,
                 min_conc=1, max_conc=8, sample_interval=45,
                 window_sec=300, log_every=1, start_conc=2, step=2):
        self.outdir = outdir
        os.makedirs(outdir, exist_ok=True)
        self.per_worker_gb = float(per_worker_gb)
        self.min_margin_gb = (float(min_margin_gb) if min_margin_gb is not None
                              else max(4.0, mem_snapshot()['total_phys_gb'] * 0.20))
        self.min_conc = int(min_conc)
        self.max_conc = int(max_conc)
        self.sample_interval = float(sample_interval)
        self.window_sec = float(window_sec)
        self.monitor_path = os.path.join(outdir, 'resource_monitor.csv')
        self._init_csv()
        self.samples = []
        self.last_change = time.time()
        self.step = max(1, int(step))
        self.current_conc = max(self.min_conc,
                                min(self.max_conc, int(start_conc)))
        self.pause_reason = None
        self.consec_errors = 0
        self.low_mem_since = None

    def _init_csv(self):
        new = not os.path.exists(self.monitor_path)
        with io.open(self.monitor_path, 'a', encoding='utf-8', newline='') as f:
            w = csv.writer(f)
            if new:
                w.writerow(['ts', 'avail_phys_gb', 'load_pct', 'avail_commit_gb',
                            'cpu_pct', 'disk_free_gb', 'conc', 'pause_reason',
                            'n_active', 'ledger_lines', 'done'])

    def sample(self, n_active=0, ledger_lines=0, done=0):
        m = mem_snapshot()
        c, cores = cpu_snapshot()
        d = disk_free_gb(self.outdir)
        rec = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S'),
               'avail_phys_gb': round(m['avail_phys_gb'], 3),
               'load_pct': m['load_pct'],
               'avail_commit_gb': round(m['avail_commit_gb'], 3),
               'cpu_pct': round(c, 1),
               'disk_free_gb': round(d, 2),
               'conc': self.current_conc,
               'pause_reason': self.pause_reason or '',
               'n_active': n_active, 'ledger_lines': ledger_lines, 'done': done}
        self.samples.append(rec)
        with io.open(self.monitor_path, 'a', encoding='utf-8', newline='') as f:
            csv.writer(f).writerow([rec[k] for k in
                ('ts','avail_phys_gb','load_pct','avail_commit_gb','cpu_pct',
                 'disk_free_gb','conc','pause_reason','n_active','ledger_lines','done')])
        return rec

    def evaluate(self):
        """返回 (建议并发, 是否暂停, 原因)。"""
        m = mem_snapshot()
        avail = m['avail_phys_gb']
        d = disk_free_gb(self.outdir)
        now = time.time()

        # 硬阻塞检查
        # 首次即低于 min_margin 直接拒绝新增（不等 5 分钟，避免启动即 OOM）
        if avail < self.min_margin_gb:
            self.pause_reason = 'available RAM %.2fGB < 安全余量 %.2fGB' % (
                avail, self.min_margin_gb)
            return 0, True, self.pause_reason
        if avail < 3.0:
            if self.low_mem_since is None:
                self.low_mem_since = now
            elif now - self.low_mem_since > 300:
                self.pause_reason = 'available RAM < 3GB 持续 5 分钟'
                return 0, True, self.pause_reason
        else:
            self.low_mem_since = None
        if 0 <= d < 20.0:
            self.pause_reason = '磁盘剩余 < 20GB'
            return self.current_conc, True, self.pause_reason
        if self.consec_errors >= 5:
            self.pause_reason = '连续 5 次异常'
            return self.current_conc, True, self.pause_reason

        # 软调整：可用内存能支撑几个 worker；按 5–10 分钟稳定窗口逐级升档
        usable = avail - self.min_margin_gb
        by_mem = max(self.min_conc, int(usable / max(0.1, self.per_worker_gb)))
        cap = min(self.max_conc, by_mem)
        if cap < self.current_conc:
            # 降档只影响后续空闲槽位，不杀在跑求解
            self.current_conc = max(self.min_conc, cap)
            self.last_change = now
        elif cap > self.current_conc and (now - self.last_change) >= self.window_sec:
            # 稳定窗口已满才升一档（+step），不频繁抖动
            self.current_conc = min(cap, self.current_conc + self.step)
            self.last_change = now
        self.pause_reason = None
        return self.current_conc, False, 'ok'

    def record_error(self):
        self.consec_errors += 1

    def record_success(self):
        self.consec_errors = 0


if __name__ == '__main__':
    LOG = io.open(r'D:/RCAIDE/_sched.log', 'w', encoding='utf-8')
    def log(*a):
        LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
    log('=== 自适应调度器自检 ===')
    m = mem_snapshot(); c, cores = cpu_snapshot()
    log('  总 RAM = %.2f GB  可用 = %.2f GB  负载 %d%%' % (
        m['total_phys_gb'], m['avail_phys_gb'], m['load_pct']))
    log('  逻辑核 = %d  CPU 瞬时 = %.1f%%' % (cores, c))
    log('')
    s = AdaptiveScheduler(r'D:/RCAIDE/research/fsaf_aircraft_metaopt/results/tmp/sched')
    log('  min_margin_gb = %.2f' % s.min_margin_gb)
    rec = s.sample()
    log('  采样 = %s' % json.dumps(rec, ensure_ascii=False))
    conc, pause, reason = s.evaluate()
    log('  建议并发 = %d  暂停 = %s  原因 = %s' % (conc, pause, reason))
    log('')
    log('=== 模拟低内存场景 ===')
    s2 = AdaptiveScheduler(r'D:/RCAIDE/research/fsaf_aircraft_metaopt/results/tmp/sched',
                            per_worker_gb=100.0)
    conc2, pause2, reason2 = s2.evaluate()
    log('  per_worker=100GB -> 并发 = %d（应压到 min_conc）' % conc2)
    LOG.close(); print('done')
