"""Block VII audit. Keep the ROISfix proxy separate from the OFZ panel."""

from collections import defaultdict
from datetime import date
import csv
from pathlib import Path
import numpy as np
from echo import DataStore, split_periods
from echo.ecm import Sample, diagnostics
from echo.product_forecast import backtest
from echo.products import ProductPanel

OUT = Path("outputs/products_check")


def short_panel(store):
    dates = store.load("products", columns=["month"])["month"].to_pylist()
    cutoff = split_periods(dates, store.config["holdout"])[1][0]
    start = date(2019, 1, 1)
    if cutoff != date(2024, 4, 1):
        raise ValueError("Recheck holdout before changing the audit period")
    quotes = defaultdict(dict)
    for r in store.load(
        "swaps",
        start=start,
        end=cutoff,
        columns=["family", "tenor", "value_date", "value"],
    ).to_pylist():
        if r["family"] != "ROISfix" or r["tenor"] not in ("2W", "2M"):
            continue
        d = r["value_date"]
        group = quotes[d.replace(day=1), r["tenor"]]
        if d in group or not np.isfinite(r["value"]):
            raise ValueError("Missing or repeated fixing")
        group[d] = r["value"]
    rows = []
    for r in store.load("products", start=start, end=cutoff).to_pylist():
        bucket = r["maturity_bucket"]
        if not r["in_partition"] or bucket not in ("short_term", "short_all", "31_90d"):
            continue
        tenor = "2M" if bucket == "31_90d" else "2W"
        days = quotes[r["month"], tenor]
        if (
            not days
            or days.keys() != quotes[r["month"], "2W"].keys()
            or days.keys() != quotes[r["month"], "2M"].keys()
        ):
            raise ValueError("Unpaired ROISfix dates")
        rows.append(
            dict(
                month=r["month"],
                series=r["instrument_id"],
                tenor=tenor,
                days=len(days),
                y_pp=100 * r["rate"],
                f_pp=100 * np.mean(list(days.values())),
                published=r["published_ts"] is not None,
                available=r["available_ts"] is not None,
            )
        )
    return sorted(rows, key=lambda r: (r["month"], r["series"]))


def write(name, rows):
    rows = list(rows)
    with (OUT / (name + ".csv")).open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    from run_products import inputs, selected, scores

    OUT.mkdir(exist_ok=True)
    short = short_panel(DataStore())
    s = Sample.from_panel(short)
    write("short_panel", short)
    write(
        "short_tests",
        [dict(window=n, **r) for n in (60, 63) for r in diagnostics(s.prefix(n))],
    )
    write("short_scores", scores(list(backtest(s))))
    rows, bases = inputs()
    checks = []
    for pos, lag, repay in [
        ("middle", 0, "bullet"),
        ("upper", 0, "bullet"),
        ("lower", 0, "bullet"),
        ("middle", 5, "bullet"),
        ("middle", 10, "bullet"),
        ("middle", 0, "equal_principal"),
    ]:
        panel = selected(
            ProductPanel.build(rows, bases, position=pos, lag=lag, repayment=repay)
        )
        missing = {r["series"] for r in panel if r["f_pp"] is None}
        sample = Sample.from_panel([r for r in panel if r["series"] not in missing])
        for r in diagnostics(sample):
            checks.append(
                dict(
                    position=pos,
                    lag=lag,
                    repayment=repay,
                    series=r["series"],
                    route=r["route"],
                    feedback_p=r["feedback_p"],
                    bounds_p=r["bounds_upper_p"],
                    eg_p=r["eg_p"],
                )
            )
        for key in sorted(missing):
            checks.append(
                dict(
                    position=pos,
                    lag=lag,
                    repayment=repay,
                    series=key,
                    route="unsupported",
                )
            )
    write("routes", checks)


if __name__ == "__main__":
    main()
