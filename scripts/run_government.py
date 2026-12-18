"""Reproduce the development-only government curve and ACM reports."""

import csv
import json
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from echo import DataStore, split_periods
from echo.acm import ACM, TENORS
from echo.gov import (
    GRID,
    government_curves,
    grid_values,
    label,
    quarter,
    quarterly_curves,
)

OUT = Path("outputs/government")


def write(name, rows):
    with (OUT / f"{name}.csv").open("w", newline="") as f:
        writer = None
        for row in rows:
            if writer is None:
                writer = csv.DictWriter(f, fieldnames=row)
                writer.writeheader()
            writer.writerow(row)


def inputs(store):
    gov = store.load("gov_zero")
    known = gov.filter(pc.is_valid(gov["yield_cc"]))
    closed = known.filter(known["quarter_closed"])
    train, locked = split_periods(
        closed["quarter"].to_pylist(), store.config["holdout"]
    )
    sample = closed.filter(pc.is_in(closed["quarter"], value_set=pa.array(train)))
    daily = government_curves(sample)
    quarters = quarterly_curves(daily)
    if [label(c.as_of) for c in quarters] != train:
        raise ValueError("Check missing or unsupported quarters")
    pq.write_table(
        sample.select(
            [
                "date",
                "quarter",
                "quarter_last",
                "quarter_closed",
                "tenor_years",
                "yield",
                "yield_cc",
                "discount_factor",
                "compounding",
                "support",
            ]
        ),
        OUT / "nodes.parquet",
    )
    yields, mask = map(np.stack, zip(*(grid_values(c) for c in daily)))
    grid = pa.table(
        dict(
            date=pa.array(
                np.repeat([c.as_of for c in daily], len(GRID)), type=pa.date32()
            ),
            tenor_years=np.tile(GRID, len(daily)),
            yield_cc=pa.array(yields.ravel(), from_pandas=True),
            log_discount=pa.array((-yields * GRID).ravel(), from_pandas=True),
            support=np.where(
                mask,
                "observed",
                np.where(np.isfinite(yields), "interpolated", "missing"),
            ).ravel(),
        )
    )
    pq.write_table(grid, OUT / "grid.parquet")
    write(
        "sample",
        [
            dict(
                first=train[0],
                last=train[-1],
                train=len(train),
                locked=len(locked),
                locked_from=locked[0],
                locked_to=locked[-1],
                unverified=len(gov) - len(known),
                open_nodes=len(known) - len(closed),
                daily=len(daily),
                nodes=len(sample),
                observed=int(mask.sum()),
                interpolated=int((~mask & np.isfinite(yields)).sum()),
            )
        ],
    )
    # Coverage metadata only. Never subtract a swap par rate from a zero yield.
    swaps = store.load(
        "swaps", columns=["family", "quote_ts", "collateral", "value_date", "tenor"]
    )
    ois = swaps.filter(pc.equal(swaps["family"], "RUB-OIS-RUOQTE"))
    if gov["event_ts"].null_count != len(gov) and ois["quote_ts"].null_count != len(
        ois
    ):
        raise ValueError("Reassess timestamped inputs and build matched OIS zeros")
    write(
        "basis_coverage",
        [
            dict(
                family="RUB-OIS-RUOQTE",
                n=len(ois),
                first=pc.min(ois["value_date"]).as_py(),
                last=pc.max(ois["value_date"]).as_py(),
                gov_timed=len(gov) - gov["event_ts"].null_count,
                ois_timed=len(ois) - ois["quote_ts"].null_count,
                collateral=len(ois) - ois["collateral"].null_count,
                matched=0,
                support="missing",
            )
        ],
    )
    write(
        "basis",
        (
            dict(
                date=c.as_of,
                tenor_years=t,
                gov_cc=c.zero(t),
                ois_cc=None,
                basis=None,
                support="missing",
                reason="no_synchronous_ois_zeros",
            )
            for c in quarters
            for t in c.times[1:]
            if t <= 10
        ),
    )
    return quarters


def decomposition(m):
    for i, d in enumerate(m.dates):
        for j, t in enumerate(GRID):
            yield dict(
                date=d,
                quarter=label(d),
                tenor_years=t,
                support="observed" if m.observed[i, j] else "interpolated",
                **{k: v[i, j] for k, v in m.history.items()},
            )


def regressions(m):
    for row, i in enumerate(np.flatnonzero(m.pairs)):
        for j, n in enumerate(TENORS):
            yield dict(
                purchase=m.dates[i],
                sale=m.dates[i + 1],
                days=m.days[i],
                buy_quarters=n,
                sell_quarters=n - 1,
                log_buy=m.log_prices[i, n - 1],
                log_sale=m.log_prices[i + 1, n - 2],
                short=-m.log_prices[i, 0],
                excess=m.returns[row, j],
            )


def window_checks(curves):
    periods = {
        "all": curves,
        "from_2010": [c for c in curves if c.as_of.year >= 2010],
        "from_2015": [c for c in curves if c.as_of.year >= 2015],
        "through_2021": [c for c in curves if c.as_of.year < 2022],
    }
    for name, sample in periods.items():
        for k in (1, 2, 3):
            m = ACM().fit(sample, k)
            h = m.history
            yield dict(
                window=name,
                start=m.dates[0],
                end=m.dates[-1],
                **m.diagnostics,
                fit_mae_bp=1e4 * np.mean(abs(h["fit_error"][:, m.pillars])),
                last_10y_eh_bp=1e4 * h["premium_eh"][-1, -1],
                last_10y_repricing_bp=1e4 * h["premium_repricing"][-1, -1],
                last_10y_fit_error_bp=1e4 * h["fit_error"][-1, -1],
            )


def expanding(curves):
    """Forecast subsequent curves and average realised log short rates with no refitting on targets."""
    actual, observed = map(np.stack, zip(*(grid_values(c) for c in curves)))
    for i in range(39, len(curves) - 1):
        next_date = curves[i + 1].as_of
        if quarter(next_date) - quarter(curves[i].as_of) != 1:
            continue
        forecasts = [("carry", actual[i], np.full(40, actual[i, 0]), False)]
        for k in (1, 2, 3):
            m = ACM().fit(curves[: i + 1], k)
            forecast = m.predict()
            forecasts.append(
                (
                    f"acm{k}",
                    forecast["yield_cc"],
                    m.history["physical_average"][-1],
                    forecast["unstable_long"],
                )
            )
        for model, pred, eh, flag in forecasts:
            for j in np.flatnonzero(observed[i] & observed[i + 1]):
                yield dict(
                    origin=curves[i].as_of,
                    target=next_date,
                    model=model,
                    support="model_only",
                    task="next_curve",
                    years=GRID[j],
                    forecast=pred[j],
                    actual=actual[i + 1, j],
                    error_bp=1e4 * (pred[j] - actual[i + 1, j]),
                    unstable_long=flag,
                )
            for n in (4, 8):
                if (
                    i + n >= len(curves)
                    or quarter(curves[i + n].as_of) - quarter(curves[i].as_of) != n
                ):
                    continue
                realised = np.mean(actual[i : i + n, 0])
                yield dict(
                    origin=curves[i].as_of,
                    target=curves[i + n].as_of,
                    model=model,
                    support="model_only",
                    task="short_average",
                    years=n / 4,
                    forecast=eh[n - 1],
                    actual=realised,
                    error_bp=1e4 * (eh[n - 1] - realised),
                    unstable_long=flag,
                )


def scores(rows):
    groups = defaultdict(list)
    for r in rows:
        term = "all" if r["task"] == "next_curve" else r["years"]
        for window in ("all", "through_2021" if r["target"].year < 2022 else "2022"):
            groups[window, r["task"], term, r["model"]].append(r)
    for (window, task, term, model), sample in groups.items():
        errors = np.array([r["error_bp"] for r in sample])
        yield dict(
            window=window,
            task=task,
            years=term,
            model=model,
            origins=len({r["origin"] for r in sample}),
            points=len(sample),
            mae_bp=np.mean(abs(errors)),
            bias_bp=errors.mean(),
            rmse_bp=np.sqrt(np.mean(errors**2)),
            unstable_origins=len({r["origin"] for r in sample if r["unstable_long"]}),
        )


def chart():
    """Render saved diagnostics without reading the data store or refitting."""

    def read(name):
        with (OUT / f"{name}.csv").open() as f:
            return list(csv.DictReader(f))

    ten = [r for r in read("decomposition") if float(r["tenor_years"]) == 10]
    mae = {
        r["model"]: float(r["mae_bp"])
        for r in read("scores")
        if r["window"] == "all" and r["task"] == "next_curve"
    }
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1050" height="465" viewBox="0 0 1050 465">',
        '<rect width="100%" height="100%" fill="white"/><g font-family="Arial, sans-serif" fill="#192d41">',
    ]

    def text(x, y, value, size=14, anchor="start", weight=400):
        svg.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{weight}" font-size="{size}">{value}</text>'
        )

    def line(x, y, end, color):
        svg.append(f'<path d="M{x} {y}H{end}" stroke="{color}" />')

    text(32, 42, "Кривая ОФЗ", 26, weight=700)
    text(
        32,
        72,
        "Оценка на выборке разработки   ·   IV квартал 2005 — II квартал 2022",
        16,
    )
    text(32, 122, "Премия за срок на 10 лет, б.п.", 18, weight=700)
    text(32, 146, "ACM с двумя факторами, относительно ожиданий под P")
    values = [float(r["premium_eh"]) * 1e4 for r in ten]
    lo = min(-100, np.floor(min(values) / 100) * 100)
    hi = max(100, np.ceil(max(values) / 100) * 100)

    def x(i):
        return 78 + 476 * i / (len(ten) - 1)

    def y(v):
        return 370 - 190 * (v - lo) / (hi - lo)

    for v in np.arange(lo, hi + 1, 100):
        line(78, y(v), 554, "#cfd9dd" if v else "#617485")
        text(66, y(v) + 5, int(v), 13, "end")
    for i, r in enumerate(ten):
        if r["quarter"].endswith("Q1") and int(r["quarter"][:4]) % 3 == 2:
            text(x(i), 394, r["quarter"][:4], 13, "middle")
    points = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(values))
    svg.append(
        f'<polyline points="{points}" fill="none" stroke="#007d79" stroke-width="2.6" stroke-linejoin="round"/>'
    )
    text(610, 122, "Ошибка прогноза КБД, б.п.", 18, weight=700)
    text(610, 146, "Средняя абсолютная ошибка за 27 кварталов")
    for i, key in enumerate(["carry", "acm1", "acm2", "acm3"]):
        yy = 190 + 52 * i
        color = "#007d79" if i == 0 else "#557493"
        text(610, yy + 6, "Перенос" if i == 0 else f"ACM × {i}", 15)
        width = 237 * mae[key] / max(mae.values())
        svg.append(
            f'<rect x="701" y="{yy - 10}" width="{width:.1f}" height="22" fill="{color}"/>'
        )
        text(1008, yy + 6, f"{mae[key]:.2f}".replace(".", ","), 15, "end", 700)
    text(610, 394, "Число после ACM обозначает число факторов.", 13)
    line(32, 415, 1016, "#cfd9dd")
    text(
        32,
        443,
        "Источник — КБД Банка России. Премия оценена внутри рынка ОФЗ. Синхронных нулевых ставок OIS нет.",
        14,
    )
    svg.append("</g></svg>")
    (OUT / "diagnostics.svg").write_text("\n".join(svg) + "\n", encoding="utf-8")


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    curves = inputs(DataStore())
    m = ACM().fit(curves)
    write("decomposition", decomposition(m))
    write("returns", regressions(m))
    write("sensitivity", window_checks(curves))
    write(
        "factors",
        (
            dict(date=d, **{f"pc{j + 1}": x for j, x in enumerate(v)})
            for d, v in zip(m.dates, m.factors)
        ),
    )
    params = dict(
        **asdict(m.params),
        pillars=GRID[m.pillars],
        tenors_quarters=TENORS,
        diagnostics=m.diagnostics,
    )
    (OUT / "parameters.json").write_text(
        json.dumps(params, default=lambda v: v.tolist(), indent=2, allow_nan=False)
        + "\n"
    )
    rows = list(expanding(curves))
    write("predictions", rows)
    write("scores", scores(rows))
    chart()
    print(m.diagnostics)


if __name__ == "__main__":
    main()
