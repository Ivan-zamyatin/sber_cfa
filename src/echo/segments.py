"""Structural scenarios for transmission across two segments."""

from dataclasses import dataclass
import numpy as np
from scipy.special import ndtr
from scipy.optimize import minimize_scalar


@dataclass(frozen=True)
class Regime:
    pi: float = 0.5
    omega: float = 1.0
    w: float = 0.2
    forward: float = np.inf
    reverse: float = np.inf


class SegmentModel:
    @staticmethod
    def evaluate(z, low, high, regime, sigma):
        r = regime
        if not (
            0 < r.pi < 1
            and 0 <= r.omega <= 1
            and 0 <= r.w <= 1
            and r.forward >= 0
            and r.reverse >= 0
            and sigma > 0
        ):
            raise ValueError("Invalid regime or scale")
        z, low, high = np.broadcast_arrays(z, low, high)
        if np.any(high < low):
            raise ValueError("Inverted corridor")
        large = np.where(z > 0, r.omega, r.pi) * z
        x = np.clip(large - r.pi * z, -r.reverse, r.forward)
        p_L = ndtr((large - x) / (r.pi * sigma))
        p_S = ndtr((z - large + x) / ((1 - r.pi) * sigma))
        m_L = low + (high - low) * p_L
        m_S = low + (high - low) * p_S
        return dict(
            x=x,
            p_L=p_L,
            p_S=p_S,
            m_L=m_L,
            m_S=m_S,
            mixed_rate=r.w * m_L + (1 - r.w) * m_S,
            slack=r.forward - x,
            shadow_limit=np.maximum(m_L - m_S, 0),
        )

    def fit(self, frame, regime=Regime(), bounds=(0.001, 2.0)):
        data = np.array(
            [[r[k] for k in ("z", "low", "high", "ruonia", "A")] for r in frame],
            dtype=float,
        )
        if len(data) < 3 or not np.isfinite(data).all():
            raise ValueError("Require complete calibration sample")
        z, low, high, y, A = data.T
        self.identified_A = np.ptp(A) > 0
        X = np.column_stack(
            [np.ones(len(y)), A if self.identified_A else np.zeros(len(y))]
        )

        def solve(logsigma):
            target = (
                y - self.evaluate(z, low, high, regime, np.exp(logsigma))["mixed_rate"]
            )
            beta = np.linalg.lstsq(X, target, rcond=None)[0]
            return np.mean((target - X @ beta) ** 2), beta

        left, right = np.log(bounds)
        grid = np.linspace(left, right, 41)
        self.profile = [(float(np.exp(t)), float(solve(t)[0])) for t in grid]
        result = minimize_scalar(
            lambda t: solve(t)[0], bounds=(left, right), method="bounded"
        )
        if not result.success:
            raise RuntimeError(result.message)
        optimum = min([*grid, result.x], key=lambda t: solve(t)[0])
        mse, (self.alpha, self.beta_A) = solve(optimum)
        self.sigma = np.exp(optimum)
        self.boundary = min(optimum - left, right - optimum) < 1e-4
        self.residual_sd = np.sqrt(mse)
        self.regime = regime
        self.near_optima = [
            scale for scale, loss in self.profile if loss <= mse * 1.01 + 1e-16
        ]
        return self

    def predict(self, z, low, high, A=0):
        return (
            self.evaluate(z, low, high, self.regime, self.sigma)["mixed_rate"]
            + self.alpha
            + self.beta_A * A
        )
