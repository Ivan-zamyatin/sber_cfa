"""Align CBR liquidity forecasts with published daily flows on development dates."""

import csv
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

from echo import DataStore, split_periods

ROOT = Path("new_data3")
OUT = Path("outputs/new_data3/liquidity_forecast_alignment.csv")
FIELDS = ("cash_flow_rub", "government_and_other_flow_rub")
PREDICTORS = (
    "cash_liquidity_effect_bn_rub",
    "government_other_liquidity_effect_bn_rub",
)
DAY = timedelta(days=1)


def align(flows):
    """Mean cumulative flow at end of day, start of day, and on observed days."""
    n = len(flows)
    return (
        sum((n - i) * v for i, v in enumerate(flows)) / n,
        sum((n - i - 1) * v for i, v in enumerate(flows)) / n,
    )


def main():
    name = "cbr_liquidity_forecasts_2019_2026.csv"
    forecasts = (ROOT / name).read_bytes()
    with ZipFile(ROOT / "CBR_weekly_liquidity_forecasts_2019-2026.zip") as archive:
        if forecasts != archive.read(name):
            raise ValueError("Forecast copies differ")
    store = DataStore()
    _, locked = split_periods(
        [
            r["start_date"]
            for r in store.load("reserve_periods").to_pylist()
            if r["status"] == "closed"
        ],
        store.config["holdout"],
    )
    cutoff = locked[0]
    fact = {
        r["value_date"]: r
        for r in store.load("liquidity_factors", end=cutoff).to_pylist()
    }
    opening = {r["value_date"] for r in store.load("liquidity", end=cutoff).to_pylist()}
    with open("data/metadata/liquidity_factors_258.csv", encoding="utf-8-sig") as file:
        flagged = {
            date.fromisoformat(r["flow_date"])
            for r in csv.DictReader(file)
            if r["flag"] == "unresolved"
        }
    result = []
    used_dates = set()
    for r in csv.DictReader(StringIO(forecasts.decode("utf-8-sig"))):
        origin, start, end = [
            date.fromisoformat(r[k])
            for k in ("forecast_date", "period_start", "period_end")
        ]
        n = (end - start).days + 1
        if n != int(r["period_days"]) or n <= 0 or origin in used_dates:
            raise ValueError(f"Invalid forecast window {origin}")
        used_dates.add(origin)
        row = dict(
            origin=origin,
            start=start,
            end=end,
            days=n,
            edition=r["source_edition"],
            same_day=origin == start,
            source=r["source_url"],
        )
        window = [start + i * DAY for i in range(n)]
        present = [d for d in window if d in fact]
        gaps = [d for d in window if d in opening and d not in fact]
        row.update(
            observed_days=len(present),
            missing_on_opening_days=len(gaps),
            unresolved_flow_dates=len(flagged.intersection(window)),
        )
        reason = "eligible"
        if end >= cutoff:
            reason = "reserved"
        elif start < min(fact) or end > max(fact):
            reason = "outside_fact_range"
        elif gaps or not present:
            reason = "incomplete"
        elif origin > start or any(not r[k] for k in PREDICTORS):
            reason = "invalid_origin_or_forecast"
        row["status"] = reason
        for label, field, predictor in zip(
            ("cash", "government"), FIELDS, PREDICTORS, strict=True
        ):
            raw = r[predictor]
            row[f"{label}_forecast"] = Decimal(raw) if raw else None
            for key in (
                "calendar_close",
                "calendar_open",
                "observed_close",
                "error",
                "weekly_sum",
            ):
                row[f"{label}_{key}"] = None
            if reason == "eligible":
                flows = [
                    Decimal(fact[d][field]) / 10**9 if d in fact else Decimal(0)
                    for d in window
                ]
                close, start_of_day = align(flows)
                obs, _ = align([flows[(d - start).days] for d in present])
                if close - start_of_day != sum(flows) / n:
                    # Decimal division can differ in the last digit.
                    if abs(close - start_of_day - sum(flows) / n) > Decimal("1e-22"):
                        raise ValueError("Timing identity failed")
                row.update(
                    {
                        f"{label}_{k}": v.quantize(Decimal(".001"))
                        for k, v in (
                            ("calendar_close", close),
                            ("calendar_open", start_of_day),
                            ("observed_close", obs),
                            ("error", close - Decimal(raw)),
                            ("weekly_sum", sum(flows)),
                        )
                    }
                )
        result.append(row)
    with OUT.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=result[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)
    print(cutoff, Counter(r["status"] for r in result))
    eligible = [r for r in result if r["status"] == "eligible"]
    for title, subset in [
        ("all", eligible),
        ("seven", [r for r in eligible if r["days"] == 7]),
        ("without unresolved", [r for r in eligible if not r["unresolved_flow_dates"]]),
    ]:
        print(title, len(subset), "same day", sum(r["same_day"] for r in subset))
        for label in ("cash", "government"):
            p = f"{label}_forecast"
            print(
                label,
                "bias",
                round(mean(r[f"{label}_error"] for r in subset), 2),
                "MAE calendar close/open, observed close, sum",
                *[
                    round(mean(abs(r[p] - r[f"{label}_{k}"]) for r in subset), 2)
                    for k in (
                        "calendar_close",
                        "calendar_open",
                        "observed_close",
                        "weekly_sum",
                    )
                ],
            )
    print("first window", eligible[0])


if __name__ == "__main__":
    main()
