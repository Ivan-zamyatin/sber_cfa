"""Audit Block VI without reselecting models or evaluating the quarterly holdout."""

import csv
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from echo import DataStore
from echo.acm import ACM
from echo.gov import government_curves, grid_values, quarter

BASE = Path("outputs/government")
OUT = Path("outputs/government_check")
LIMIT = date(2022, 7, 1)


def read(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write(name, rows):
    rows = list(rows)
    with (OUT / f"{name}.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def archived_times(root):
    """Report source metadata only, never promote tradetime to publication time."""
    for path in sorted((root / "metadata/audit_sources/gcurve").glob("gov*.json")):
        data = json.loads(path.read_text())
        d, t = data["params"]["data"][0][:2]

        def records(key):
            part = data[key]
            return [
                dict(zip(part["columns"], row, strict=True)) for row in part["data"]
            ]

        nodes = records("yearyields")
        bonds = records("securities")
        if not all((r["tradedate"], r["tradetime"]) == (d, t) for r in nodes + bonds):
            raise ValueError(f"Inconsistent ISS times in {path}")
        yield dict(
            file=path.name,
            date=d,
            tradetime=t,
            nodes=len(nodes),
            securities=len(bonds),
            two_sided_bonds=sum(
                0 < (b["bidprice"] or 0) <= (b["askprice"] or 0) for b in bonds
            ),
            development=date.fromisoformat(d) < LIMIT,
        )


def overlap(store, stamps):
    gov = store.load("gov_zero", columns=["date", "event_ts", "published_ts"])
    dates = set(gov["date"].to_pylist())
    timed = {date.fromisoformat(r["date"]): r["tradetime"] for r in stamps}
    swaps = store.load(
        "swaps",
        columns=[
            "family",
            "value_date",
            "quote_ts",
            "collateral",
            "bid",
            "ask",
            "conventions_id",
        ],
    )
    grouped = defaultdict(list)
    for r in swaps.to_pylist():
        if r["family"] in {"RUB-OIS-RUOQTE", "ROISfix", "OIS_OFFSHORE"}:
            grouped[r["family"]].append(r)
    for name, rows in sorted(grouped.items()):
        common = dates.intersection(r["value_date"] for r in rows)
        yield dict(
            family=name,
            rows=len(rows),
            first=min(r["value_date"] for r in rows),
            common_days=len(common),
            common_development=sum(date(2005, 12, 5) <= d < LIMIT for d in common),
            days_with_iss_clock=len(common.intersection(timed)),
            gov_event_ts=len(gov) - gov["event_ts"].null_count,
            gov_published_ts=len(gov) - gov["published_ts"].null_count,
            quote_ts=sum(r["quote_ts"] is not None for r in rows),
            bid_and_ask=sum(
                r["bid"] is not None and r["ask"] is not None for r in rows
            ),
            collateral=sum(bool(r["collateral"]) for r in rows),
            conventions=sum(bool(r["conventions_id"]) for r in rows),
        )


def daily_groups(table):
    if max(table["date"].to_pylist()) >= LIMIT:
        raise ValueError("Quarterly holdout is locked")
    groups = defaultdict(list)
    for c in government_curves(table, closed_only=True):
        groups[quarter(c.as_of)].append(c)
    keys = sorted(groups)
    if np.any(np.diff(keys) != 1):
        raise ValueError("A quarterly transition is missing")
    return [groups[k] for k in keys]


def evaluate(groups, offset, skip):
    """Shift the input snapshots only. Keep the next quarter-end targets unchanged."""
    sample = [g[-1 - offset] for g in groups][skip:]
    if sample[-1].as_of >= LIMIT:
        raise ValueError("Quarterly holdout is locked")
    estimates = []
    # 40 observations from 2006Q1 in the shortest training set.
    for i in range(40, len(groups)):
        model = ACM().fit(sample[: i + 1 - skip], 2)
        h = model.history
        origin = model.dates[-1]
        recorded = groups[i][-1].as_of
        row = dict(
            skip=skip,
            offset=offset,
            quarter_end=recorded,
            as_of=origin,
            n=len(model.dates),
            radius_p=model.diagnostics["radius_p"],
            radius_q=model.diagnostics["radius_q"],
            unstable=model.diagnostics["unstable_long"],
            premium_10y_bp=1e4 * h["premium_eh"][-1, -1],
            next_target=None,
            carry_mae_bp=None,
            acm2_mae_bp=None,
        )
        if i + 1 < len(groups):
            target = groups[i + 1][-1]
            y, mask = grid_values(target)
            mask &= model.observed[-1]
            if mask.sum() != 9:
                raise ValueError("Different scoring pillars")
            row["next_target"] = target.as_of
            for name, pred in (
                ("carry", h["actual_yield"][-1]),
                ("acm2", model.predict()["yield_cc"]),
            ):
                row[name + "_mae_bp"] = 1e4 * np.mean(abs(pred[mask] - y[mask]))
        estimates.append(row)
    return estimates


def summaries(groups):
    history = []
    summary = []
    for skip in [0, 1]:
        for offset in [0, 1, 4]:
            rows = evaluate(groups, offset, skip)
            history.extend(rows)
            scores = rows[:-1]
            carry = np.array([r["carry_mae_bp"] for r in scores])
            acm = np.array([r["acm2_mae_bp"] for r in scores])
            summary.append(
                dict(
                    start=groups[skip][0].as_of.year,
                    offset=offset,
                    n=len(scores),
                    carry_mae_bp=carry.mean(),
                    acm2_mae_bp=acm.mean(),
                    acm2_wins=int((acm < carry).sum()),
                    unstable=sum(r["unstable"] for r in rows),
                    last=rows[-1]["as_of"],
                    last_10y_bp=rows[-1]["premium_10y_bp"],
                    last_radius_q=rows[-1]["radius_q"],
                )
            )
    return history, summary


def paired(rows, *, phases=None):
    """One loss per forecast origin. Moving blocks cover at least the forecast horizon."""
    rng = np.random.default_rng(20261215)
    for task, years, block in [
        ("next_curve", None, 4),
        ("short_average", 1.0, 4),
        ("short_average", 2.0, 8),
    ]:
        losses = defaultdict(dict)
        for r in rows:
            if date.fromisoformat(r["target"]) >= LIMIT:
                raise ValueError("Holdout target")
            if r["task"] != task or (years and float(r["years"]) != years):
                continue
            key = (r["origin"], r["target"], r["years"])
            if key in losses[r["model"]]:
                raise ValueError("Duplicate forecast")
            losses[r["model"]][key] = abs(float(r["error_bp"]))
        base = losses["carry"]
        origins = sorted({k[0] for k in base})
        n = len(origins)
        if n <= block or np.any(
            np.diff([quarter(date.fromisoformat(d)) for d in origins]) != 1
        ):
            raise ValueError("Insufficient consecutive forecast origins")
        starts = rng.integers(0, n - block + 1, size=(10000, int(np.ceil(n / block))))
        idx = (starts[:, :, None] + np.arange(block)).reshape(len(starts), -1)[:, :n]
        for name in ("acm1", "acm2", "acm3"):
            model = losses[name]
            if base.keys() != model.keys():
                raise ValueError("Unpaired predictions")
            diff = np.array(
                [
                    np.mean([model[k] - base[k] for k in base if k[0] == o])
                    for o in origins
                ]
            )
            if years and phases is not None:
                # Each phase takes one origin every H quarters. The phases
                # themselves share information and are not independent samples.
                for shift in range(block):
                    errors = diff[shift::block]
                    phases.append(
                        dict(
                            years=years,
                            model=name,
                            shift=shift,
                            first=origins[shift],
                            last=origins[shift::block][-1],
                            n=len(errors),
                            delta_bp=errors.mean(),
                            wins=int((errors < 0).sum()),
                        )
                    )
            lo, hi = np.quantile(diff[idx].mean(1), [0.025, 0.975])
            # Drop a whole contiguous window of forecast origins as a stronger stress.
            sums = np.convolve(diff, np.ones(block), mode="valid")
            minus_block = (diff.sum() - sums) / (n - block)
            yield dict(
                task=task,
                years=years,
                model=name,
                n=n,
                block=block,
                delta_bp=diff.mean(),
                lo=lo,
                hi=hi,
                wins=int((diff < 0).sum()),
                min_without_block_bp=minus_block.min(),
                max_without_block_bp=minus_block.max(),
                min_without_one_bp=(diff.sum() - max(diff)) / (n - 1),
                max_without_one_bp=(diff.sum() - min(diff)) / (n - 1),
            )


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    store = DataStore()
    stamps = list(archived_times(store.root))
    write("iss_clocks", stamps)
    write("overlap", overlap(store, stamps))
    clock_dates = {date.fromisoformat(r["date"]): r for r in stamps}
    manual = read(
        store.root / "raw/swaps_20261215/cbonds_offshore_ruonia_manual_quotes.csv"
    )
    by_day = defaultdict(list)
    for r in manual:
        by_day[r["quote_date"]].append(r)
    write(
        "offshore_times",
        (
            dict(
                date=d,
                rows=len(obs),
                timed=sum(bool(r["quote_time_local"]) for r in obs),
                gov_time=clock_dates.get(date.fromisoformat(d), {}).get("tradetime"),
            )
            for d, obs in sorted(by_day.items())
        ),
    )
    groups = daily_groups(pq.read_table(BASE / "nodes.parquet"))
    raw = store.load(
        "gov_zero",
        end=LIMIT,
        columns=["date", "quarter", "quarter_last", "tenor_years", "yield_cc"],
    )
    by_q = defaultdict(list)
    for r in raw.to_pylist():
        if r["tenor_years"] == 0.25:
            by_q[quarter(r["date"])].append(r)
    audit = []
    for g in groups:
        rows = by_q[quarter(g[-1].as_of)]
        if [r["date"] for r in rows if r["quarter_last"]] != [g[-1].as_of]:
            raise ValueError("Quarter end differs from source")
        if {r["date"] for r in rows if r["yield_cc"] is not None} != {
            c.as_of for c in g
        }:
            raise ValueError("Daily coverage differs from archived inputs")
        audit.append(
            dict(
                quarter=rows[0]["quarter"],
                raw_dates=len(rows),
                usable_dates=len(g),
                first=g[0].as_of,
                last=g[-1].as_of,
                iss_clock=clock_dates.get(g[-1].as_of, {}).get("tradetime"),
                two_sided_bonds=clock_dates.get(g[-1].as_of, {}).get("two_sided_bonds"),
                previous=g[-2].as_of,
                fifth_last=g[-5].as_of,
            )
        )
    write("quarter_ends", audit)
    history, summary = summaries(groups)
    write("windows", history)
    write("sensitivity", summary)
    phases = []
    write("paired", paired(read(BASE / "predictions.csv"), phases=phases))
    write("nonoverlap", phases)


if __name__ == "__main__":
    main()
