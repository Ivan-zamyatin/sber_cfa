"""One-factor Hull–White control on consecutive weekly zero curves (ACT/365)."""

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.optimize import minimize

_NODES, _WEIGHTS = np.polynomial.legendre.leggauss(12)


def _B(a, t):
    return -np.expm1(-a * t) / a


def _spline(curve):
    if len(curve.times) < 4:
        raise ValueError("Need at least three positive maturities")
    return CubicSpline(curve.times, curve.logs, extrapolate=False)


def _quadrature(spline, h):
    if not 0 < h <= spline.x[-1]:
        raise ValueError("Outside curve support")
    edges = np.r_[spline.x[spline.x < h], h]
    half = np.diff(edges)[:, None] / 2
    t = (edges[:-1, None] + half * (1 + _NODES)).ravel()
    return t, (half * _WEIGHTS).ravel(), -spline(t, 1), -spline(t, 2)


def _theta(quad, a, sigma, lambda0):
    t, _, f, df = quad
    return df + a * f + sigma**2 * _B(2 * a, t) + sigma * lambda0


class _Transition:
    def __init__(self, curve, dt, tenors):
        s = _spline(curve)
        tau = np.asarray(tenors, dtype=float)
        if (
            tau.ndim != 1
            or not tau.size
            or not np.all((tau > 0) & (dt + tau <= s.x[-1]))
        ):
            raise ValueError("Unsupported forecast tenor")
        self.dt, self.tau = dt, tau
        self.quad = _quadrature(s, dt)
        self.r0, self.f = -s(0, 1), -s(dt, 1)
        self.dlog = s(dt + tau) - s(dt)

    def moments(self, a, sigma, lambda0, noise):
        t, w, _, _ = self.quad
        m = np.exp(-a * self.dt) * self.r0 + w @ (
            np.exp(-a * (self.dt - t)) * _theta(self.quad, a, sigma, lambda0)
        )
        v = sigma**2 * _B(2 * a, self.dt)
        B = _B(a, self.tau)
        b = B / self.tau
        logA = self.dlog + B * self.f - 0.5 * v * B**2
        return -logA / self.tau + b * m, v * np.outer(b, b) + noise**2 * np.eye(len(b))


class HWCheck:
    """Fixed lambda1=0 so a_P=a_Q=a. Independent observation noise in rate units."""

    def __init__(self, noise_bp=2.0, *, a=0.5, sigma=0.01, lambda0=0.0):
        if (
            not np.isfinite([noise_bp, a, sigma, lambda0]).all()
            or min(noise_bp, a, sigma) <= 0
        ):
            raise ValueError("Invalid Hull–White parameters")
        self.noise = noise_bp * 1e-4
        self.a, self.sigma, self.lambda0 = a, sigma, lambda0

    def forecast(self, curve, next_date, tenors):
        transition = _Transition(curve, curve.time(next_date), tenors)
        return transition.moments(self.a, self.sigma, self.lambda0, self.noise)

    def premium(self, curve, horizon):
        h = curve.time(horizon)
        s = _spline(curve)
        quad = _quadrature(s, h)
        t, w, _, _ = quad
        # Integrate the conditional mean over [0,h] by reversing the two integrals.
        total = -s(0, 1) * _B(self.a, h) + w @ (
            _B(self.a, h - t) * _theta(quad, self.a, self.sigma, self.lambda0)
        )
        return float((-s(h) - total) / h)

    def fit(self, curves):
        curves = list(curves)
        if len(curves) < 3:
            raise ValueError("Need at least three weekly curves")
        labels = {(c.index, c.collateral, c.method) for c in curves}
        if len(labels) != 1 or not curves[0].index or not curves[0].collateral:
            raise ValueError("Require one documented curve family")
        common = curves[0].times[1:]
        for c in curves[1:]:
            common = np.intersect1d(common, c.times[1:])
        transitions = []
        for c, nxt in zip(curves, curves[1:]):
            dt = c.time(nxt.as_of)
            if dt <= 0 or c.as_of.isocalendar()[:2] == nxt.as_of.isocalendar()[:2]:
                raise ValueError("Supply ordered weekly curves")
            tau = common[common + dt <= c.times[-1]]
            if len(tau) < 2:
                raise ValueError("Insufficient supported common tenors")
            y = -nxt.logs[np.searchsorted(nxt.times, tau)] / tau
            transitions.append((_Transition(c, dt, tau), y))

        def nll(x):
            loss = 0.0
            for tr, y in transitions:
                mu, cov = tr.moments(*np.exp(x[:2]), x[2], self.noise)
                L = np.linalg.cholesky(cov)
                z = np.linalg.solve(L, y - mu)
                loss += np.log(np.diag(L)).sum() + 0.5 * (
                    z @ z + len(y) * np.log(2 * np.pi)
                )
            return loss

        res = minimize(
            nll,
            [np.log(self.a), np.log(self.sigma), self.lambda0],
            method="L-BFGS-B",
            bounds=[(-7, 4), (-14, 0), (-20, 20)],
        )
        if not res.success or not np.isfinite(res.fun):
            raise RuntimeError(res.message)
        self.a, self.sigma = np.exp(res.x[:2])
        self.lambda0 = res.x[2]
        self.nll = res.fun
        self.n_transitions = len(transitions)
        self.n_observations = sum(len(y) for _, y in transitions)
        return self
