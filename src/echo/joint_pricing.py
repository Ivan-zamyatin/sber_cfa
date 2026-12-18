"""Vectorized single-coupon OIS and reverse price sensitivities on a common tape."""

import numpy as np
from scipy.special import ndtr

from .pressure import features


class BatchOIS:
    """Same-day grid fixings, end-of-day announcements effective next session."""

    def __init__(self, quotes, tape):
        self.tape = tape
        b = len(quotes)
        m = max(len(q.grid) for q in quotes)
        self.m = m
        self.step = np.zeros((m, b, 1))
        self.obs = np.zeros_like(self.step)
        self.reset = np.ones_like(self.step)
        self.flags = np.zeros((m, b, 5))
        self.jump = np.zeros_like(self.step, dtype=bool)
        self.future = np.zeros_like(self.step, dtype=bool)
        self.initial = np.array([q.state.z for q in quotes], dtype=float)[:, None]
        self.level = np.array([q.state.k_active for q in quotes])[:, None]
        self.lo = np.array([q.state.corridor[0] for q in quotes])[:, None] - self.level
        self.width = np.array(
            [q.state.corridor[1] - q.state.corridor[0] for q in quotes]
        )[:, None]
        self.alpha = np.array([q.contract.fixed[0].alpha for q in quotes])
        for j, q in enumerate(quotes):
            leg = q.contract
            if (
                len(leg.fixed) != 1
                or len(leg.floating) != 1
                or leg.method != "RUONIA-OIS-COMPOUND"
                or q.hybrid
                or q.state.effective_date
            ):
                raise ValueError("Require standard pricing")
            c = leg.floating[0]
            dates = [g["start"] for g in q.grid]
            if (
                c.pay != leg.fixed[0].pay
                or c.pay != q.grid[-1]["end"]
                or any(v is not None for v in c.already_fixed)
                or len(c.fixing_dates) != len(set(c.fixing_dates))
                or not set(c.fixing_dates) <= set(dates)
            ):
                raise ValueError("Require standard pricing")
            acc = dict(zip(c.fixing_dates, c.accruals))
            self.initial[j] *= (q.grid[0]["pu_end"] - dates[0]) / (
                q.grid[0]["pu_end"] - q.grid[0]["pu_start"]
            )
            for e in q.events:
                if (
                    e.release <= dates[0]
                    or not e.after_fixing
                    or any(e.release < d < e.effective for d in dates)
                ):
                    raise ValueError("Require standard pricing")
            for i, g in enumerate(q.grid):
                d = g["start"]
                end = g["end"]
                if d != g["fixing_date"]:
                    raise ValueError("Require standard pricing")
                first = d == g["pu_start"]
                terminal = g["pu_last_start"]
                self.step[i, j] = g.get("delta", (end - d).days / 365)
                self.obs[i, j] = acc.get(d, 0.0)
                self.reset[i, j] = not first
                self.flags[i, j] = features(
                    dict(
                        first=first,
                        last=d == terminal,
                        month_end=d.month != end.month,
                        long_interval=(end - d).days > 1,
                    )
                )
                self.jump[i, j] = i > 0 and any(
                    dates[i - 1] <= e.release < d and e.effective <= d for e in q.events
                )
                count = sum(
                    d <= e.release and e.effective <= terminal and e.release < terminal
                    for e in q.events
                )
                if count > 1:
                    raise ValueError("Require standard pricing")
                self.future[i, j] = count

    def prices(self, x):
        m = self.m
        n = len(self.tape.policy)
        shape = (m, len(self.level), n)
        k, z = np.empty(shape), np.empty(shape)
        k[0] = self.level
        z[0] = self.initial
        sk, sz, s = np.exp(x[[2, 9, 12]])
        base = self.flags @ x[4:9]
        for i in range(1, m):
            k[i] = np.where(
                self.jump[i],
                x[0] + x[1] * k[i - 1] + sk * (self.tape.policy[:, i] - x[14]),
                k[i - 1],
            )
            z[i] = (
                base[i, :, None]
                + self.reset[i] * x[3] * z[i - 1]
                + sz * (self.tape.liquidity[:, i] - x[15])
            )
        v = z / s
        A = self.future * (x[0] + (x[1] - 1) * k)
        r = k + self.lo + self.width * ndtr(v) + x[10] + x[11] * A
        if np.min(r * self.step) < -0.5:
            raise ArithmeticError("Tail in calibration")
        discount = np.exp(-np.log1p(r * self.step).sum(0))
        floating = np.expm1(np.log1p(r * self.obs).sum(0))
        price = (discount * floating).sum(1) / discount.sum(1) / self.alpha
        # Derivative of the ratio of PV sums, including discount to lagged payment.
        weight = discount / (discount.sum(1) * self.alpha)[:, None]
        g = weight * (
            (1 + floating) * self.obs / (1 + self.obs * r)
            - (floating - (price * self.alpha)[:, None])
            * self.step
            / (1 + self.step * r)
        )
        jac = np.zeros((len(price), 16))

        def total(a):
            return a.sum(axis=(0, 2))

        jac[:, 10] = total(g)
        jac[:, 11] = total(g * A)
        jac[:, 0] = x[11] * total(g * self.future)
        jac[:, 1] = x[11] * total(g * self.future * k)
        gz = g * self.width * np.exp(-0.5 * v * v) / (s * np.sqrt(2 * np.pi))
        jac[:, 12] = -total(gz * z)
        g *= 1 + x[11] * (x[1] - 1) * self.future
        for i in range(m - 1, 0, -1):
            gj = g[i] * self.jump[i]
            w = gj.sum(1)
            jac[:, 0] += w
            jac[:, 1] += (gj * k[i - 1]).sum(1)
            jac[:, 2] += (gj * (k[i] - x[0] - x[1] * k[i - 1])).sum(1)
            jac[:, 14] -= w * sk
            g[i - 1] += g[i] + (x[1] - 1) * gj
            lag = self.reset[i] * z[i - 1]
            jac[:, 3] += (gz[i] * lag).sum(1)
            jac[:, 4:9] += gz[i].sum(1)[:, None] * self.flags[i]
            jac[:, 9] += (gz[i] * (z[i] - base[i, :, None] - x[3] * lag)).sum(1)
            jac[:, 15] -= sz * gz[i].sum(1)
            gz[i - 1] += x[3] * self.reset[i] * gz[i]
        return price, jac
