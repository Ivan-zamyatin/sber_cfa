from datetime import datetime, time
from pathlib import Path
import csv
import numpy as np
from echo import DataStore, PressureModel, SegmentModel, Regime, split_periods
from echo.data import MSK
from echo.short_rate import prepare, paths
from echo.pressure_check import signal, unrestricted, Flat


def write(name, rows):
    out = Path("outputs/pressure_check")
    out.mkdir(exist_ok=True)
    with (out / (name + ".csv")).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def main():
    s = DataStore()
    cfg = s.config["short_rate"]
    pu, _ = prepare(s)
    train, _ = split_periods(pu, s.config["holdout"])
    opening = {
        r["value_date"]: r["current_accounts_rub"]
        for r in s.load(
            "liquidity", columns=["value_date", "current_accounts_rub"]
        ).to_pylist()
    }
    rng = np.random.default_rng(cfg["seed"])
    histories = {k: [] for k in ("raw", "scaled", "opening")}
    losses = []
    fits = []
    profiles = []
    for i, pid in enumerate(train):
        data = pu[pid]
        loss = dict(pu_id=pid)
        if i >= cfg["min_periods"]:
            tape = rng.standard_normal((len(data), cfg["draws"]))
        for kind, hist in histories.items():
            rows = [dict(r, z=signal(r, kind, opening.get(r["start"]))) for r in data]
            if i >= cfg["min_periods"]:
                cutoff = datetime.combine(
                    rows[0]["start"], time(s.config["decision_hour"]), MSK
                )
                sample = [r for r in hist if r["update"] and r["update"] <= cutoff]
                pressure = PressureModel().fit(hist)
                actual, forecast = paths(rows, pressure, tape)
                flat = Flat().fit(sample)
                if kind == "raw":
                    loss["flat"] = np.mean(abs(actual - forecast(flat)))
                for label, bound, limit in [
                    ("base", 2, np.inf),
                    ("wide", 100, np.inf),
                    ("limited", 100, 0.005),
                ]:
                    name = kind + "_" + label
                    fit = SegmentModel().fit(
                        sample, Regime(forward=limit), (0.001, bound)
                    )
                    loss[name] = np.mean(abs(actual - forecast(fit)))
                    fits.append(
                        dict(
                            pu_id=pid,
                            model=name,
                            rho_raw=unrestricted(hist),
                            rho_without_final=unrestricted(hist, True),
                            rho=pressure.rho,
                            sigma=fit.sigma,
                            boundary=fit.boundary,
                            flat_loss_pct=100 * (flat.mse / fit.residual_sd**2 - 1),
                        )
                    )
                    if pid == train[-1] and label != "base":
                        for sigma, mse in fit.profile:
                            profiles.append(
                                dict(
                                    model=name, sigma=sigma, rmse_bp=1e4 * np.sqrt(mse)
                                )
                            )
            hist.extend(rows)
        if i >= cfg["min_periods"]:
            losses.append(loss)
    write("fits", fits)
    write("losses", losses)
    write("profiles", profiles)
    idx = rng.integers(len(losses), size=(5000, len(losses)))
    scores = []
    for name in list(losses[0])[1:]:

        def contrast(other):
            diff = np.array([r[name] - r[other] for r in losses])
            return diff.mean(), *np.quantile(diff[idx].mean(1), [0.025, 0.975])

        diff, lower, upper = contrast("raw_base")
        df, lf, uf = contrast("flat")
        group = [r for r in fits if r["model"] == name]

        def med(k):
            return np.median([r[k] for r in group]) if group else None

        scores.append(
            dict(
                model=name,
                mae=np.mean([r[name] for r in losses]),
                vs_base=diff,
                lo=lower,
                hi=upper,
                vs_flat=df,
                flat_lo=lf,
                flat_hi=uf,
                rho=med("rho_raw"),
                rho_no_last=med("rho_without_final"),
                sigma=med("sigma"),
                boundary=sum(r["boundary"] for r in group),
                flat_loss_pct=med("flat_loss_pct"),
            )
        )
    write("scores", scores)


if __name__ == "__main__":
    main()
