"""Matched pre-holdout checks. No target quote used to set its own lambda."""

from pathlib import Path
from dataclasses import replace
import csv
import numpy as np
from echo import PressureModel, SegmentModel, Regime, Pricer
from echo.risk import paired, implied, quote
from check_lambda import main as replay

root = Path("outputs/review")


def read(file):
    with open("outputs/" + file + ".csv") as f:
        return list(csv.DictReader(f))


def write(name, rows):
    root.mkdir(exist_ok=True)
    with (root / (name + ".csv")).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def main():
    realised = {
        r["date"]: r
        for r in read("curves/realised_scenarios")
        if r["provider_id"] == "93208"
    }
    records = []
    past = []

    def review(base, state, grid, contract, target, market, pu, train, t, seed):
        d = state.as_of
        if past and d <= past[-1][0]:
            raise ValueError("Nonchronological replay")
        hist = [x for pid in train if pid < state.pu_id for x in pu[pid]]
        sample = [x for x in hist if x["update"] and x["update"] <= t]
        raw = replace(
            base,
            pressure=PressureModel().fit(hist),
            segment=SegmentModel().fit(sample, Regime()),
            pressure_mode="raw",
            hybrid=None,
        )
        cases = {
            "original": raw,
            "scaled_ar": replace(base, hybrid=None),
            "hybrid": base,
        }
        if past:
            cases.update(
                previous=replace(base, lambda_k=past[-1][1]),
                median=replace(base, lambda_k=float(np.median([v for _, v in past]))),
            )
        tape = paired(grid, 4096, seed + 7)
        actual = realised[str(d)]
        assert str(contract.fixed[-1].pay) == actual["pay"]
        next_date = min(a for a, k in market if k == "93208" and a > d)
        for name, engine in cases.items():
            q = engine.simulate(state, grid, tape, "Q")
            pricer = Pricer()
            par = pricer.swap(q, contract)["par"]
            coupon = contract.floating[0]
            rates = {a: q.rate[:, i] for i, a in enumerate(q.dates)}
            growth = sum(
                np.log1p(rates[a] * delta)
                for a, delta in zip(coupon.fixing_dates, coupon.accruals, strict=True)
            )
            physical = (
                np.expm1(growth).mean() / contract.fixed[0].alpha
                if not engine.lambda_k
                else None
            )
            records.append(
                dict(
                    date=d,
                    model=name,
                    lk=engine.lambda_k,
                    prior=past[-1][0] if past else None,
                    quote=target["value"],
                    next_date=next_date,
                    next_quote=market[next_date, "93208"]["value"],
                    par=par,
                    physical=physical,
                    realised=actual["realised_par"],
                    tail=q.tail_frequency,
                )
            )
        paired_tape = paired(grid, 2048, seed)
        fit = implied(
            lambda lk: quote(base, state, grid, paired_tape, contract, lk)["par"],
            target["value"],
        )
        if fit["status"] == "fit":
            past.append((d, fit["lambda_k"]))

    replay(review)
    write("dates", records)
    scores = []
    contrasts = []
    for target, models in [
        ("realised", ["original", "scaled_ar", "hybrid", "daily_mid"]),
        ("quote", ["original", "scaled_ar", "hybrid", "previous", "median"]),
        (
            "next_quote",
            ["original", "scaled_ar", "hybrid", "previous", "median", "daily_mid"],
        ),
    ]:
        errors = {}
        for model in models:
            aa = [
                r
                for r in records
                if r["model"] == ("hybrid" if model == "daily_mid" else model)
                and (target == "realised" or r["prior"])
            ]
            field = (
                "quote"
                if model == "daily_mid"
                else "physical"
                if target == "realised"
                else "par"
            )
            err = np.array([r[field] - float(r[target]) for r in aa]) * 1e4
            errors[model] = abs(err)
            scores.append(
                dict(
                    target=target,
                    model=model,
                    n=len(err),
                    mae=np.abs(err).mean(),
                    rmse=np.sqrt(np.mean(err**2)),
                    bias=err.mean(),
                    median_abs=np.median(abs(err)),
                )
            )
        for model, ref in [
            ("hybrid", "original"),
            ("hybrid", "daily_mid"),
            ("previous", "hybrid"),
            ("median", "hybrid"),
        ]:
            if model not in errors or ref not in errors:
                continue
            delta = errors[model] - errors[ref]
            rng = np.random.default_rng(42)
            lo, hi = np.quantile(
                rng.choice(delta, (10000, len(delta))).mean(1), [0.025, 0.975]
            )
            contrasts.append(
                dict(
                    target=target,
                    model=model,
                    reference=ref,
                    n=len(delta),
                    wins=int((delta < 0).sum()),
                    difference=delta.mean(),
                    lower=lo,
                    upper=hi,
                )
            )
    write("contrasts", contrasts)
    write("scores", scores)
    a = read("short_rate/mae_by_period")
    b = read("pressure_check/losses")
    c = read("scale_check/losses")
    for x, y, z in zip(a, b, c, strict=True):
        assert x["pu_id"] == y["pu_id"] == z["pu_id"]
        np.testing.assert_allclose(float(x["w0_Finf"]), float(y["raw_base"]))
        np.testing.assert_allclose(float(y["scaled_wide"]), float(z["scaled_free"]))


if __name__ == "__main__":
    main()
