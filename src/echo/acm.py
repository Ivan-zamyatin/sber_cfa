"""Quarterly ACM decomposition for original government zero-curve pillars (I.18)."""

from dataclasses import dataclass

import numpy as np

from .gov import GRID, government_curves, grid_values, quarter, quarterly_curves

TENORS = np.array([2, 4, 8, 12, 20, 28, 40])


def excess_returns(log_prices):
    """Rows are consecutive purchase/sale dates. Columns start at one quarter."""
    p = np.asarray(log_prices, dtype=float)
    if p.ndim != 2 or p.shape[1] != 40 or not np.isfinite(p).all():
        raise ValueError("Require 40 finite log prices per date")
    return p[1:, TENORS - 2] - p[:-1, TENORS - 1] + p[:-1, :1]


def _solve(x, y):
    coef, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
    if rank < x.shape[1]:
        raise np.linalg.LinAlgError("Incomplete regression rank")
    return coef


def _radius(matrix):
    return float(np.max(np.abs(np.linalg.eigvals(matrix))))


@dataclass(frozen=True)
class Parameters:
    mean: np.ndarray
    loadings: np.ndarray
    mu: np.ndarray
    phi: np.ndarray
    sigma: np.ndarray
    a: np.ndarray
    beta: np.ndarray
    c: np.ndarray
    residual_var: float
    lambda0: np.ndarray
    lambda1: np.ndarray
    delta0: float
    delta1: np.ndarray

    def recursion(self, *, risk=True, noise=True):
        """Log price coefficients A_n, B_n for n=1,...,40."""
        drift = self.mu - self.lambda0 if risk else self.mu
        transition = self.phi - self.lambda1 if risk else self.phi
        variance = self.residual_var if noise else 0.0
        A = np.empty(len(GRID))
        B = np.empty((len(GRID), len(drift)))
        A[0], B[0] = -self.delta0, -self.delta1
        for i, b in enumerate(B[:-1]):
            A[i + 1] = (
                A[i] + b @ drift + 0.5 * (b @ self.sigma @ b + variance) - self.delta0
            )
            B[i + 1] = transition.T @ b - self.delta1
        return A, B

    def yields(self, x, **options):
        a, b = self.recursion(**options)
        return -(a + x @ b.T) / GRID

    def physical_average(self, x):
        short = []
        for _ in GRID:
            short.append(self.delta0 + x @ self.delta1)
            x = self.mu + x @ self.phi.T
        return np.cumsum(np.stack(short, axis=-1), axis=-1) / GRID


def _estimate(y, pillars, pairs, rx, k, *, periods_per_year=4):
    if pairs.sum() <= 1 + 2 * k:
        raise np.linalg.LinAlgError("Not enough adjacent quarters")
    original = y[:, pillars]
    mean = original.mean(0)
    centered = original - mean
    _, singular, vt = np.linalg.svd(centered, full_matrices=False)
    if len(singular) < k or singular[k - 1] <= np.finfo(float).eps * max(
        centered.shape
    ) * max(1.0, singular[0]):
        raise np.linalg.LinAlgError("Degenerate PCA")
    loadings = vt[:k].copy()
    loadings *= np.sign(loadings[np.arange(k), np.argmax(abs(loadings), axis=1)])[
        :, None
    ]
    x = centered @ loadings.T
    lag = x[:-1][pairs]
    lead = x[1:][pairs]
    design = np.column_stack([np.ones(len(lag)), lag])
    var = _solve(design, lead)
    v = lead - design @ var
    sigma = v.T @ v / len(v)
    reg = np.column_stack([np.ones(len(v)), v, lag])
    coef = _solve(reg, rx)
    a, beta, c = coef[0], coef[1 : k + 1].T, coef[k + 1 :].T
    residual_var = np.mean((rx - reg @ coef) ** 2)
    d = np.sum((beta @ sigma) * beta, axis=1) + residual_var
    lambda0 = _solve(beta, a + d / 2)
    lambda1 = _solve(beta, c)
    delta = _solve(np.column_stack([np.ones(len(y)), x]), y[:, 0] / periods_per_year)
    return (
        Parameters(
            mean,
            loadings,
            var[0],
            var[1:].T,
            sigma,
            a,
            beta,
            c,
            residual_var,
            lambda0,
            lambda1,
            delta[0],
            delta[1:],
        ),
        x,
        v,
    )


class ACM:
    """Fit on gov_zero Arrow data or original ZeroCurves for completed quarters."""

    def fit(self, zeros, n_factors=2, *, eligible=None):
        if n_factors not in (1, 2, 3):
            raise ValueError("Use 1, 2 or 3 factors")
        if hasattr(zeros, "to_pylist"):
            zeros = government_curves(zeros, closed_only=True)
        curves = quarterly_curves(zeros, eligible)
        if len(curves) < 5:
            raise ValueError("Insufficient supported quarters")
        self.dates = [c.as_of for c in curves]
        ids = np.array([quarter(d) for d in self.dates])
        self.pairs = np.diff(ids) == 1
        self.days = np.array([(b - a).days for a, b in zip(self.dates, self.dates[1:])])
        y, observed = map(np.stack, zip(*(grid_values(c) for c in curves)))
        self.observed = observed
        self.pillars = observed.all(0)
        self.log_prices = -GRID * y
        self.returns = excess_returns(self.log_prices)[self.pairs]
        for k in range(n_factors, 0, -1):
            try:
                self.params, self.factors, self.innovations = _estimate(
                    y, self.pillars, self.pairs, self.returns, k
                )
                break
            except np.linalg.LinAlgError as exc:
                if k == 1:
                    raise ValueError("Degenerate or insufficient ACM sample") from exc
        p = self.params
        run = max(map(len, np.split(ids, np.flatnonzero(~self.pairs) + 1)))
        rp, rq = _radius(p.phi), _radius(p.phi - p.lambda1)
        self.diagnostics = dict(
            requested=n_factors,
            factors=k,
            rank_reduced=k < n_factors,
            quarters=len(ids),
            pairs=int(self.pairs.sum()),
            longest_run=run,
            exploratory=run < 40,
            radius_p=rp,
            radius_q=rq,
            stable_p=rp < 1,
            stable_q=rq < 1,
            unstable_long=max(rp, rq) >= 1,
        )
        fitted = p.yields(self.factors)
        physical = p.physical_average(self.factors)
        zero = p.yields(self.factors, risk=False)
        self.history = dict(
            fitted_yield=fitted,
            actual_yield=y,
            physical_average=physical,
            zero_risk_yield=zero,
            premium_eh=fitted - physical,
            premium_repricing=fitted - zero,
            fit_error=y - fitted,
            fitted_no_noise=p.yields(self.factors, noise=False),
            zero_risk_no_noise=p.yields(self.factors, risk=False, noise=False),
        )
        if not all(np.isfinite(a).all() for a in self.history.values()):
            raise ArithmeticError("Nonfinite ACM recursion")
        return self

    def predict(self, steps=1):
        """Forecast a future government curve, never an extrapolated basis."""
        if not isinstance(steps, int) or steps < 1:
            raise ValueError("Expected positive quarter count")
        p = self.params
        x = self.factors[-1]
        for _ in range(steps):
            x = p.mu + p.phi @ x
        return dict(
            years=GRID.copy(),
            yield_cc=p.yields(x),
            support="model_only",
            unstable_long=self.diagnostics["unstable_long"],
        )
