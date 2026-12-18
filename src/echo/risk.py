"""One-factor implied decision risk prices on a common shock tape."""

from dataclasses import replace
from scipy.optimize import brentq
import numpy as np
from .pricing import Pricer
from .paths import ShockTape


def paired(grid, n, seed):
    t = ShockTape.normal(grid, n, seed)
    return ShockTape(*(np.concatenate((a, -a)) for a in (t.policy, t.liquidity)))


def implied(price, target, bound=8.0):
    if not np.isfinite(target) or bound <= 0:
        raise ValueError("Invalid target or search interval")
    mid = price(0.0)
    slope = (price(0.01) - price(-0.01)) / 0.02 * 1e4
    if not np.isfinite([mid, slope]).all():
        raise ValueError("Invalid price")
    result = dict(neutral=mid, slope_bp=slope, lambda_k=None, status="weak")
    if abs(slope) < 0.1:
        return result
    if (price(-bound) - target) * (price(bound) - target) > 0:
        return dict(result, status="outside")
    root = brentq(lambda x: price(x) - target, -bound, bound, xtol=1e-7)
    return dict(result, lambda_k=root, status="fit")


def quote(engine, state, grid, tape, contract, lk):
    paths = replace(engine, lambda_k=lk).simulate(state, grid, tape, "Q")
    return Pricer().swap(paths, contract)


def long_price(engine, state, grid, contract, lk, seed):
    """Combine independent path blocks using annuity weights."""
    pv = []
    ann = []
    for i in range(16):
        tape = paired(grid, 2048, [seed, i])
        paths = replace(engine, lambda_k=lk).simulate(state, grid, tape, "Q")
        p = Pricer().swap(paths, contract)
        a = sum(c.alpha * paths.discount(c.pay).mean() for c in contract.fixed)
        pv.append(a * p["par"])
        ann.append(a)
        del paths
        if len(ann) in (4, 8, 16):
            par = sum(pv) / sum(ann)
            se = (
                np.std(np.array(pv) - par * np.array(ann), ddof=1)
                / np.sqrt(len(ann))
                / np.mean(ann)
                * 1e4
            )
            if se < 0.5:
                break
    return dict(par=par, se_bp=se, n_paths=len(ann) * 4096)
