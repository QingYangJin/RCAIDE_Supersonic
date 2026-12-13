# -*- coding: utf-8 -*-
"""GP 核心：Matérn 5/2 ARD 高斯过程 + EI/LogEI 采集函数。

六臂中 M01/M04/M05/M06 共用本模块的核、拟合、输入输出尺度与候选池生成，
保证「GP-EI/FSAF 共享 GP 核/拟合/输入输出尺度/候选池/可行性筛选」（Issue #24 §2）。
"""
import numpy as np

# Matérn 5/2 常数
_SQ5 = np.sqrt(5.0)


def matern52(X1, X2, ls, sf2):
    """Matérn 5/2 ARD 协方差。

    X1: (n1, d), X2: (n2, d), ls: (d,), sf2: 标量
    """
    X1 = np.atleast_2d(X1)
    X2 = np.atleast_2d(X2)
    d = X1.shape[1]
    ls = np.asarray(ls, float).reshape(d)
    # 距离 r = sqrt(sum(((x1-x2)/ls)^2))
    diff = (X1[:, None, :] - X2[None, :, :]) / ls[None, None, :]
    r = np.sqrt(np.sum(diff * diff, axis=2))
    return sf2 * (1.0 + _SQ5 * r + 5.0 / 3.0 * r * r) * np.exp(-_SQ5 * r)


class GPModel(object):
    """标准化输入输出的 GP 回归（Matérn 5/2 ARD）。

    尺度约定（六臂共享）：
      - 输入按边界归一化到 [0, 1]
      - 输出标准化为 (y - mean) / std
      这样核超参与长度尺度对所有臂可比。
    """

    def __init__(self, lo, hi, names, length_scale=None, signal_var=1.0, noise=1e-6):
        self.names = list(names)
        self.lo = np.array([lo[k] for k in self.names], float)
        self.hi = np.array([hi[k] for k in self.names], float)
        self.span = np.maximum(self.hi - self.lo, 1e-12)
        d = len(self.names)
        self.length_scale = np.full(d, 0.3) if length_scale is None else np.asarray(length_scale, float)
        self.signal_var = float(signal_var)
        self.noise = float(noise)
        self.Xn = None      # 归一化输入
        self.y_raw = None
        self.y_mean = 0.0
        self.y_std = 1.0
        self.K_inv = None
        self.alpha = None

    def normalize(self, X):
        X = np.atleast_2d(np.asarray(X, float))
        return (X - self.lo) / self.span

    def fit(self, X, y):
        """X: (n, d) 原始尺度；y: (n,) 越小越好。"""
        X = np.atleast_2d(np.asarray(X, float))
        y = np.asarray(y, float).reshape(-1)
        mask = np.isfinite(y)
        X, y = X[mask], y[mask]
        if len(y) == 0:
            return self
        self.Xn = self.normalize(X)
        self.y_raw = y
        self.y_mean = float(np.mean(y))
        self.y_std = float(np.std(y)) or 1.0
        yn = (y - self.y_mean) / self.y_std
        K = matern52(self.Xn, self.Xn, self.length_scale, self.signal_var)
        K = K + (self.noise + 1e-8) * np.eye(len(K))
        try:
            self.K_inv = np.linalg.inv(K)
        except np.linalg.LinAlgError:
            self.K_inv = np.linalg.pinv(K)
        self.alpha = self.K_inv @ yn
        return self

    def predict(self, X):
        """返回 (mu, sigma)，均为原始 y 尺度。"""
        if self.Xn is None or self.alpha is None:
            raise RuntimeError('GP not fitted')
        X = np.atleast_2d(np.asarray(X, float))
        Xn = self.normalize(X)
        Ks = matern52(Xn, self.Xn, self.length_scale, self.signal_var)
        mu_n = Ks @ self.alpha
        v = np.linalg.solve(self.signal_var * np.eye(len(self.Xn)) + 1e-12 * np.eye(len(self.Xn)),
                            np.eye(len(self.Xn))) if False else None
        # 方差：k(x,x) - k*^T K^-1 k*
        kss = np.full(len(Xn), self.signal_var)
        var_n = kss - np.sum((Ks @ self.K_inv) * Ks, axis=1)
        var_n = np.maximum(var_n, 1e-12)
        mu = mu_n * self.y_std + self.y_mean
        sigma = np.sqrt(var_n) * self.y_std
        return mu, sigma


def expected_improvement(mu, sigma, best, xi=0.01):
    """EI（最小化）。"""
    from math import erf, sqrt, exp, pi
    mu = np.asarray(mu, float)
    sigma = np.asarray(sigma, float)
    sigma = np.maximum(sigma, 1e-12)
    z = (best - mu - xi) / sigma
    # 标准正态 cdf/pdf
    cdf = 0.5 * (1.0 + np.vectorize(erf)(z / sqrt(2.0)))
    pdf = np.exp(-0.5 * z * z) / sqrt(2.0 * pi)
    ei = (best - mu - xi) * cdf + sigma * pdf
    return np.maximum(ei, 0.0)


def log_ei(mu, sigma, best, xi=0.01):
    """LogEI，数值更稳。"""
    ei = expected_improvement(mu, sigma, best, xi)
    return np.log(np.maximum(ei, 1e-300))


def candidate_pool(lo, hi, names, n, rng):
    """共享候选池生成（六臂相同规则）。"""
    pts = []
    for _ in range(n):
        pts.append(np.array([lo[k] + rng.random() * (hi[k] - lo[k]) for k in names], float))
    return np.array(pts)


if __name__ == '__main__':
    # 自检：拟合一个简单函数
    rng = np.random.default_rng(0)
    d = 3
    lo = {('x%d' % (i + 1)): 0.0 for i in range(d)}
    hi = {('x%d' % (i + 1)): 1.0 for i in range(d)}
    names = list(lo.keys())
    X = rng.random((20, d))
    y = np.sum((X - 0.5) ** 2, axis=1)
    gp = GPModel(lo, hi, names).fit(X, y)
    mu, sd = gp.predict(X)
    print('=== GP 拟合自检 ===')
    print('n=%d  max|mu-y|=%.4e  mean sd=%.4e' % (len(y), np.max(np.abs(mu - y)), np.mean(sd)))
    Xt = rng.random((5, d))
    mu2, sd2 = gp.predict(Xt)
    yt = np.sum((Xt - 0.5) ** 2, axis=1)
    print('外推点 max|mu-y|=%.4e  sd范围 [%.4e, %.4e]' % (
        np.max(np.abs(mu2 - yt)), sd2.min(), sd2.max()))
    ei = expected_improvement(mu2, sd2, y.min())
    print('EI =', np.round(ei, 6))
    print('LogEI =', np.round(log_ei(mu2, sd2, y.min()), 3))
    # 确定性检查
    gp2 = GPModel(lo, hi, names).fit(X, y)
    mu3, sd3 = gp2.predict(Xt)
    print('两次拟合一致 =', np.allclose(mu2, mu3) and np.allclose(sd2, sd3))
