"""Sensitivity to lagged product changes and calendar shifts, with stable ECM roots."""

from datetime import date

import numpy as np
from run_products import SEED, inputs, selected, write

from echo.ecm import ProductECM, Sample
from echo.products import ProductPanel


def main():
    s = Sample.from_panel(selected(ProductPanel.build(*inputs())))
    controls = [
        [d.month == 12, d >= date(2014, 12, 1), d >= date(2022, 3, 1)] for d in s.months
    ]
    model = ProductECM(lag_y=True, seed=SEED).fit(
        s, target_accept=0.995, controls=controls
    )
    write("lag_chains", [model.diagnostics])
    if not model.diagnostics["passed"]:
        raise ValueError("Lagged specification failed diagnostics")
    paths = model.response(model.draws)
    b = model.draws["beta"]
    h = model.half_time(paths, b, b)
    write(
        "lag_sensitivity",
        [
            dict(
                series=name,
                median_phi=np.median(model.draws["phi"][:, j]),
                initial_bp=np.median(paths[:, j, 0]) * 100,
                median_h=np.nanmedian(h[:, j]),
                censored=np.isinf(h[:, j]).mean(),
            )
            for j, name in enumerate(model.names)
        ],
    )


if __name__ == "__main__":
    main()
