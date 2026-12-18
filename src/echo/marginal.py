"""Conditional reserve pricing for one averaging period, with a supplied key path.

Rows of loadings are pre-terminal-facility eligible balances, columns are
independent news revealed AFTER each fixing. All rates are annual fractions.
No estimation, calendar inference or automatic use of future observations.
"""

import numpy as np
from scipy.special import ndtr


def balance_loadings(days, persistence, shock_sd):
    """Balance deviations x[i] = persistence*x[i-1] + shock_sd[i]*eps[i].

    Persistence is per interval. For permanent flow shocks set it to one.
    """
    d = np.asarray(days, float)
    if (d.ndim != 1 or not d.size or not np.isfinite(d).all() or np.any(d <= 0)
            or not np.isfinite(persistence) or not 0 <= persistence <= 1):
        raise ValueError("Invalid intervals or persistence")
    sd = np.broadcast_to(np.asarray(shock_sd, float), d.shape)
    if not np.isfinite(sd).all() or np.any(sd < 0):
        raise ValueError("Invalid shock scale")
    lag = np.arange(d.size)[:, None] - np.arange(d.size)
    return np.where(lag >= 0, persistence ** np.maximum(lag, 0), 0) * sd


def reserve_paths(need, days, means, loadings, innovations, key, lower, upper):
    """Marginal rates in the unlimited-averaging benchmark, one PU per call.

    need is outstanding currency-days. means and loadings are in currency.
    The known terminal corridor sets marginal settlement costs. A flag marks
    where the current corridor calls for a constrained model instead.
    """
    d = np.asarray(days, float)
    if d.ndim != 1 or not d.size or np.any(d <= 0):
        raise ValueError("Invalid reserve days")
    n = len(d)
    mu, k, lo, hi = [np.broadcast_to(np.asarray(x, float), (n,))
                     for x in (means, key, lower, upper)]
    L = np.asarray(loadings, float)
    eps = np.asarray(innovations, float)
    if (L.shape != (n, n) or np.any(np.triu(L, 1)) or eps.ndim != 2
            or eps.shape[1] != n or not len(eps) or np.ndim(need)
            or not all(np.isfinite(x).all() for x in (need, d, mu, L, eps, k, lo, hi))
            or np.any(lo > k) or np.any(k > hi)):
        raise ValueError("Invalid conditional inputs")
    weights = d @ L
    variance = np.cumsum((weights[::-1] ** 2))[::-1]
    if variance[-1] <= 0:
        raise ValueError("Require unresolved terminal risk at the last fixing")
    # The shock at column i affects the next fixing, never the current one.
    learned = np.zeros_like(eps)
    learned[:, 1:] = np.cumsum(eps[:, :-1] * weights[:-1], axis=1)
    gap = need - d @ mu - learned
    p = ndtr(gap / np.sqrt(variance))
    rate = lo[-1] + (hi[-1] - lo[-1]) * p
    return dict(gap=gap, variance=variance, weights=weights, p=p,
                rate=rate, spread=rate - k, outside=(rate < lo) | (rate > hi))


def roll_rate(rates, accruals, alpha=None):
    """Annualised cost of refinancing principal and interest at each reset.

    Use one column per distinct simple interest interval. Combine accrual
    fractions first if a fixing was split at a reserve boundary.
    """
    r, delta = np.asarray(rates, float), np.asarray(accruals, float)
    if (r.ndim < 1 or delta.ndim != 1 or not delta.size or r.shape[-1] != len(delta)
            or not np.isfinite(delta).all() or np.any(delta <= 0)
            or not np.isfinite(r).all() or np.any(r * delta <= -1)):
        raise ValueError("Invalid accruals")
    alpha = delta.sum() if alpha is None else float(alpha)
    if not np.isfinite(alpha) or alpha <= 0:
        raise ValueError("Invalid year fraction")
    return np.expm1(np.log1p(r * delta).sum(axis=-1)) / alpha
