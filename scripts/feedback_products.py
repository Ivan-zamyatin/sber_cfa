"""Joint adjustment diagnostic in the pre-2022 window."""

import numpy as np
from run_products import SEED, inputs, selected, write

from echo.ecm import ProductECM, Sample
from echo.products import ProductPanel


def main():
    s = Sample.from_panel(selected(ProductPanel.build(*inputs()))).prefix(96)
    model = ProductECM(feedback=True, seed=SEED).fit(s, target_accept=0.995)
    ds = model.idata.posterior
    rows = []
    for j, key in enumerate(model.names):
        row = dict(series=key, end=s.months[-1], **model.diagnostics)
        k, b, t, lag_coef, u, v = [
            ds[name].values[:, :, j].ravel()
            for name in [
                "kappa",
                "beta",
                "theta0",
                "theta1",
                "market_loading",
                "market_lag",
            ]
        ]
        # State is the equilibrium gap and lagged change in the market rate.
        transition = np.array(
            [[1 - k + (t - b) * u, lag_coef + (t - b) * v], [u, v]]
        ).transpose(2, 0, 1)
        unstable = np.max(abs(np.linalg.eigvals(transition)), axis=1) >= 1
        lo, med, hi = (
            np.quantile(u, [0.05, 0.5, 0.95])
            if model.diagnostics["passed"]
            else (None, None, None)
        )
        rows.append(
            dict(
                **row,
                loading_lo=lo,
                loading=med,
                loading_hi=hi,
                unstable=unstable.mean(),
            )
        )
    write("feedback", rows)


if __name__ == "__main__":
    main()
