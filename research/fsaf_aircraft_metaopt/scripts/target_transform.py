# -*- coding: utf-8 -*-
"""目标变换与特征构造（Issue #25 R1.1）。

硬缺陷（上游指出）：
  旧 arms_fixed.py::FSAFDriver.ask 把 GP 的正油耗预测均值 mu_J（kg）
  与负 incumbent 一起送入网络，尺度与符号不一致。

修复：统一固定每任务目标仿射变换
  f = (J_ref - J) / s        s > 0

于是：
  f_mean      = (J_ref - mu_J) / s
  f_std       = sigma_J / s
  f_incumbent = (J_ref - J_best) / s     # 最大化语义，越大越好
  t_perc      = charged / B

特征顺序严格按 function_gym.py:110:
  [posterior_mean, posterior_std, incumbent, timestep_perc]

J_ref 与 s 只能来自**付费共同基准**（32 个初始化点），不得读取测试最优或未来标签。
"""
import numpy as np


class TargetTransform(object):
    """目标仿射变换 f = (J_ref - J) / s。

    J_ref: 参考油耗（kg），来自共同付费初始化点的中位数或均值
    s    : 尺度（kg），来自共同付费初始化点的 IQR 或 std，必须 > 0

    两个量都只在**已付费数据**上标定，之后冻结。
    """

    def __init__(self, j_ref, s):
        if not np.isfinite(j_ref):
            raise ValueError('J_ref 必须有限，实际 %r' % (j_ref,))
        if not (np.isfinite(s) and s > 0):
            raise ValueError('尺度 s 必须 > 0，实际 %r' % (s,))
        self.j_ref = float(j_ref)
        self.s = float(s)
        self.frozen = True
        self.n_calib = 0

    @classmethod
    def from_paid_points(cls, J):
        """用已付费的共同初始化油耗标定。至少 2 个点。"""
        J = np.asarray([v for v in np.asarray(J, float).ravel() if np.isfinite(v)])
        if J.size < 2:
            raise ValueError('标定需要 >= 2 个有限付费点，实际 %d' % J.size)
        j_ref = float(np.median(J))
        q75, q25 = np.percentile(J, 75), np.percentile(J, 25)
        s = float(q75 - q25)
        if not (s > 0):
            s = float(np.std(J))
        if not (s > 0):
            s = max(1e-6, abs(j_ref) * 1e-3)
        obj = cls(j_ref, s)
        obj.n_calib = int(J.size)
        return obj

    # ---- 前向：油耗 -> 最大化目标 ----
    def f(self, J):
        return (self.j_ref - np.asarray(J, float)) / self.s

    # ---- 反向：最大化目标 -> 油耗 ----
    def j(self, f):
        return self.j_ref - np.asarray(f, float) * self.s

    # ---- 特征构造（严格按原版顺序）----
    def build_state(self, mu_J, sigma_J, j_best, t_perc):
        """mu_J, sigma_J: GP 后验（kg）；j_best: 当前最佳油耗（kg）。"""
        mu_J = np.asarray(mu_J, float).ravel()
        sigma_J = np.abs(np.asarray(sigma_J, float).ravel())
        n = mu_J.size
        if sigma_J.size != n:
            raise ValueError('mu/sigma 长度不一致: %d vs %d' % (n, sigma_J.size))
        f_mean = self.f(mu_J)
        f_std = sigma_J / self.s
        f_inc = float(self.f(j_best))
        return np.stack([
            f_mean.astype(np.float32),
            f_std.astype(np.float32),
            np.full(n, f_inc, dtype=np.float32),
            np.full(n, float(t_perc), dtype=np.float32),
        ], axis=1)

    def to_dict(self):
        return {'j_ref': self.j_ref, 's': self.s, 'n_calib': self.n_calib,
                'formula': 'f = (J_ref - J) / s'}


def calibrate_from_driver(driver):
    """从驱动器的**已付费**观测中取可行点标定。只读，不额外求解。"""
    J = [y for y, f in zip(driver.y, driver.feas) if f and np.isfinite(y)]
    return TargetTransform.from_paid_points(J)


if __name__ == '__main__':
    LOG = open(r'D:/RCAIDE/_tt.log', 'w', encoding='utf-8')
    def log(*a):
        LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
    log('=== 目标变换自检 ===')
    J = np.array([3992.146, 3950.0, 4010.0, 3900.0, 4050.0])
    tt = TargetTransform.from_paid_points(J)
    log('  J_ref=%.3f  s=%.3f  n_calib=%d' % (tt.j_ref, tt.s, tt.n_calib))
    log('')
    log('  仿射一致性：f(J_ref) 应 = 0')
    log('    f(J_ref) = %.10f' % float(tt.f(tt.j_ref)))
    log('  往返：j(f(J)) 应 = J')
    back = tt.j(tt.f(J))
    log('    max|j(f(J)) - J| = %.3e' % float(np.max(np.abs(back - J))))
    log('  单调性：J 越小 f 越大')
    order_ok = np.all(np.diff(tt.f(J[np.argsort(J)])) < 0)
    log('    %s' % order_ok)
    log('')
    log('=== 特征构造 ===')
    mu = np.array([3900.0, 4000.0, 4100.0])
    sd = np.array([50.0, 80.0, 120.0])
    st = tt.build_state(mu, sd, 3900.0, 0.25)
    log('  state shape = %s' % (st.shape,))
    for i in range(st.shape[0]):
        log('    [%.4f, %.4f, %.4f, %.4f]' % tuple(st[i]))
    log('')
    log('  检查：incumbent 列应恒等于 f(3900) = %.4f' % float(tt.f(3900.0)))
    log('    实际 = %.4f' % float(st[0, 2]))
    log('  t_perc 列应恒等于 0.25，实际 = %.4f' % float(st[0, 3]))
    log('')
    log('=== 符号检查：更好油耗 -> 更大 f_mean ===')
    mu2 = np.array([3800.0, 4200.0])
    st2 = tt.build_state(mu2, np.array([10.0, 10.0]), 3800.0, 0.5)
    log('  J=3800 -> f=%.4f' % st2[0, 0])
    log('  J=4200 -> f=%.4f' % st2[1, 0])
    log('  3800 的 f 更大 = %s' % (st2[0, 0] > st2[1, 0]))
    LOG.close(); print('done')