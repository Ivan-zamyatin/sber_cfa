"""Ex-post ARDL attribution. Reuse the same draws and dates as rolling validation."""

from collections import defaultdict
from datetime import date

import numpy as np
from export_products import read
from run_products import SEED, inputs, selected, write

from echo.ecm import Sample
from echo.product_forecast import forecast, shocks
from echo.products import ProductPanel


def attribution():
    raw, bases = inputs()
    panel = selected(ProductPanel.build(raw, bases))
    sample = Sample.from_panel(panel)
    alts = {}
    for position in ("lower", "upper"):
        other = ProductPanel.build(raw, bases, position=position)
        alts[position] = {(r["month"], r["series"]): r["f_pp"] for r in other}
    cells = defaultdict(list)
    for r in read("rolling_predictions"):
        if r["method"] == "ardl":
            cells[date.fromisoformat(r["origin"])].append(r)
    for check in read("rolling_chains"):
        origin = date.fromisoformat(check["origin"])
        if check["passed"] != "True":
            continue
        n = sample.months.index(origin) + 1
        train = sample.prefix(n)
        horizon = min(12, len(sample.months) - n)
        idx, draws = shocks(train, horizon, 4 * int(check["draws"]), [SEED, n])
        simulated = forecast(train, "ardl", idx, draws).median
        realized = sample.f[n : n + horizon]
        paths = {"middle": realized}
        for pos, alt in alts.items():
            paths[pos] = np.array(
                [
                    [alt[m, key] for key in sample.names]
                    for m in sample.months[n : n + horizon]
                ],
                dtype=float,
            )
        conditional = {}
        for pos, levels in paths.items():
            increments = np.diff(np.vstack([train.f[-1], levels]), axis=0)
            conditional[pos] = forecast(
                train, "ardl", idx, np.broadcast_to(increments, draws.shape)
            ).median
        for r in cells[origin]:
            h, key = int(r["h"]), r["series"]
            ij = (h - 1, sample.names.index(key))
            y = float(r["actual_pp"])
            pred = simulated[ij]
            if abs(pred - float(r["forecast_pp"])) > 1e-9:
                raise ValueError("Inconsistent ex-ante forecast")
            mid = conditional["middle"][ij]
            for pos, values in conditional.items():
                alt = values[ij]
                valid = np.isfinite(alt)
                yield dict(
                    origin=origin,
                    target=r["target"],
                    h=h,
                    series=key,
                    position=pos,
                    supported=valid,
                    error_bp=100 * (pred - y),
                    market_bp=100 * (pred - mid),
                    term_bp=100 * (mid - alt) if valid else None,
                    remaining_bp=100 * (alt - y) if valid else None,
                    conditional_mid_bp=100 * (mid - y),
                )


if __name__ == "__main__":
    write("ardl_attribution", attribution())
