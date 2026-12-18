"""Weekly pseudo-real exercise on the explicit OIS 1M template."""

import csv
from bisect import bisect_right
from collections import defaultdict
from copy import copy
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np

from echo import (
    DataStore,
    Decision,
    MarketCalendar,
    Pricer,
    Regime,
    Sessions,
    State,
    Swap,
    ZeroCurve,
    split_periods,
    template_legs,
)
from echo.data import MSK
from echo.hw import HWCheck
from echo.joint import (
    NAMES,
    JointModel,
    Observation,
    Training,
    engine_for,
    quote_scale,
    standard_prices,
)
from echo.pressure_check import signal
from echo.risk import long_price, paired
from echo.short_rate import prepare

OUT = Path("outputs/joint")


def prepare_joint(s, as_of=None):
    cfg = s.config["joint"]
    cutoff = datetime.combine(
        as_of or date.fromisoformat(cfg["train_until"]), time(13), MSK
    )
    pu, _ = prepare(s)
    train, test = split_periods(pu, s.config["holdout"])
    end = pu[test[0]][0]["start"]
    if cutoff.date() >= end:
        raise ValueError("Reserved window")
    calendar = MarketCalendar(s)
    archive = {r["start"]: r for pid in train for r in pu[pid]}
    sessions = Sessions([*archive, end])
    banks = calendar.dates("bank")
    events = s.load("policy", end=end).sort_by("meeting_date").to_pylist()
    known = [e for e in events if e["available_ts"] and e["available_ts"] <= cutoff]
    scheduled = [
        Decision(d, banks[bisect_right(banks, d)], True)
        for d in [r["meeting_date"] for r in events if r["scheduled"]]
    ]
    days = []
    for d, r in archive.items():
        if r["end"] > cutoff.date() or not r["update"] or r["update"] > cutoff:
            continue
        terminal = pu[r["pu_id"]][-1]["start"]
        now = datetime.combine(d, time(13), MSK)
        pending = [
            e["announced_rate"]
            for e in known
            if e["available_ts"] <= now
            and e["effective_date"]
            and d < e["effective_date"] <= terminal
        ]
        n = sum(d <= e.release and e.effective <= terminal for e in scheduled)
        days.append(
            dict(
                r,
                z=signal(r, "scaled"),
                pending_level=pending[-1] if pending else r["key"],
                n_future=n,
            )
        )
    spec = s.config["instruments"][cfg["template"]]
    groups = defaultdict(list)
    for row in s.load(
        "swaps",
        end=end,
        columns=[
            "value_date",
            "provider_id",
            "value",
            "bid",
            "ask",
            "meeting_date_flag",
        ],
    ).to_pylist():
        d = row["value_date"]
        if (
            row["provider_id"] != cfg["template"]
            or d not in archive
            or row["meeting_date_flag"]
        ):
            continue
        try:
            fixed, floating = template_legs(spec, d, sessions)
        except ValueError as exc:
            if str(exc) == "Calendar coverage":
                continue
            raise
        # Avoid windows where a prior decision is pending at the origin.
        if any(e.release < d < e.effective for e in scheduled):
            continue
        pay = fixed[-1].pay
        if d < cutoff.date() <= pay:
            continue
        grid = calendar.intervals(d, pay, sessions.days)
        for g in grid:
            period = pu[g["pu_id"]]
            g.update(
                pu_start=period[0]["start"],
                pu_end=period[-1]["end"],
                pu_last_start=period[-1]["start"],
            )
        future = tuple(
            e for e in scheduled if d < e.release <= grid[-1]["pu_last_start"]
        )
        r = archive[d]
        st = State(
            d,
            r["key"],
            r["key"],
            None,
            r["z"],
            r["pu_id"],
            (r["low"], r["high"]),
            "observed",
        )
        scale = quote_scale(row["bid"], row["ask"], fallback_bp=cfg["scales_bp"][0])
        q = Observation(
            st,
            grid,
            future,
            Swap(fixed, floating),
            row["value"],
            spec["tenor"],
            scale,
            datetime.combine(d, time.max, MSK),
        )
        groups[d.isocalendar()[:2]].append(q)
    weekly = [max(groups[k], key=lambda q: q.state.as_of) for k in sorted(groups)]
    return (
        Training(
            cutoff, known, days, [q for q in weekly if q.state.as_of < cutoff.date()]
        ),
        [q for q in weekly if q.state.as_of >= cutoff.date()],
        archive,
    )


def fit(s, as_of=None):
    cfg = s.config["joint"]
    tr, validation, archive = prepare_joint(s, as_of)
    tape = paired(
        range(max(len(q.grid) for q in tr.quotes)), cfg["paths"] // 2, cfg["seed"]
    )
    print(len(tr.days), len(tr.quotes), len(validation), flush=True)
    model = JointModel(cfg["starts"], cfg["seed"], cfg["rank_tol"]).fit(
        tr, Regime(), tape
    )
    print("Joint NLL", sum(model.components["joint"]), flush=True)
    p = standard_prices(model.params, model.regime, tr.quotes, tape)
    print(
        "Max pricing difference",
        np.max(abs(p - model.prices(model.params)[0])),
        flush=True,
    )
    np.testing.assert_allclose(p, model.prices(model.params)[0], atol=1e-12, rtol=0)
    return model, validation, archive


def write(name, rows):
    OUT.mkdir(exist_ok=True, parents=True)
    with (OUT / (name + ".csv")).open("w", newline="") as f:
        writer = None
        for row in rows:
            if writer is None:
                writer = csv.DictWriter(f, fieldnames=row)
                writer.writeheader()
            writer.writerow(row)
            f.flush()


def _replicas(args):
    model, seed, offset, size = args
    return [
        dict(row, replica=offset + row["replica"])
        for row in model.bootstrap(size, seed)
    ]


def bootstrap(model, cfg):
    from multiprocessing import get_context

    n = cfg["bootstrap"]
    tasks = [(model, [cfg["seed"], 5, i], i, min(5, n - i)) for i in range(0, n, 5)]
    with get_context("spawn").Pool(5) as pool:
        write(
            "bootstrap", (row for group in pool.imap(_replicas, tasks) for row in group)
        )


def compound(c, alpha, rates):
    return (
        np.expm1(
            sum(
                np.log1p(rates(d) * delta)
                for d, delta in zip(c.fixing_dates, c.accruals, strict=True)
            )
        )
        / alpha
    )


def evaluate(s, model, validation, archive):
    cfg = s.config["joint"]
    samples = []
    fits = []
    trials = []
    current = None
    for i, q in enumerate(validation):
        d = q.state.as_of
        if current != (d.year, d.month):
            if current is not None:
                model, _, _ = fit(s, d)
            current = (d.year, d.month)
            cutoff = model.train.cutoff
            if cutoff.date() > d:
                raise ValueError("Future calibration")
            spread = np.mean([r["spread"] for r in model.train.days])
            for name, x in model.estimates().items():
                fits.append(
                    dict(
                        cutoff=cutoff,
                        model=name,
                        days=len(model.train.days),
                        decisions=len(model.physical.K),
                        quotes=len(model.market),
                        rank_ratio=model.rank_ratio,
                        second=model.second,
                        **dict(zip(NAMES, x)),
                        **dict(
                            zip(
                                ["events", "pressure", "measurement", "price"],
                                model.components[name],
                            )
                        ),
                    )
                )
            trials.extend(
                dict(cutoff=cutoff, start=j + 1, **row)
                for j, row in enumerate(model.trials)
            )
        c = q.contract.floating[0]
        alpha = q.contract.fixed[0].alpha
        actual = compound(c, alpha, lambda day: archive[day]["ruonia"])
        constant = compound(c, alpha, lambda _: q.state.k_active + spread)
        tape = paired(q.grid, cfg["check_paths"] // 2, [cfg["seed"], 6, i])
        next_mid = validation[i + 1].market if i + 1 < len(validation) else None

        def add(name, pred, quote, dec=None):
            samples.append(
                dict(
                    cutoff=cutoff,
                    date=d,
                    pay=c.pay,
                    model=name,
                    actual=actual,
                    pred=pred,
                    market=q.market,
                    quote=quote,
                    realised_bp=(pred - actual) * 1e4,
                    quote_bp=(quote - q.market) * 1e4,
                    next_bp=None if next_mid is None else (quote - next_mid) * 1e4,
                    **{
                        k: dec[k] if dec else None
                        for k in (
                            "P_mean",
                            "Q_mean",
                            "risk_shift",
                            "convexity",
                            "term_premium",
                            "closure",
                        )
                    },
                )
            )

        add("constant", constant, constant)
        for name, x in model.estimates().items():
            engine = engine_for(x, model.regime, q)
            p, qn = [
                engine.simulate(q.state, q.grid, tape, measure)
                for measure in ("P", "Q")
            ]
            pred = compound(c, alpha, lambda day: p.rate[:, p.position(day)]).mean()
            dec = Pricer().decompose(p, qn, [c.pay])[0]
            add(name, pred, Pricer().swap(qn, q.contract)["par"], dec)
    write("fits", fits)
    write("starts", trials)
    write("validation", samples)
    scores = []
    for name in ("constant", "physical", "two_step", "joint"):
        rows = [r for r in samples if r["model"] == name]
        mae = {
            k: np.mean([abs(r[k]) for r in rows if r[k] is not None])
            for k in ("realised_bp", "quote_bp", "next_bp")
        }
        scores.append(
            dict(
                model=name,
                n=len(rows),
                n_next=len(rows) - 1,
                **mae,
                sum_bp=mae["realised_bp"] + mae["quote_bp"],
            )
        )
    write("scores", scores)


def reprice(model, cfg):
    x = model.params
    quotes = model.train.quotes
    original = model.prices(x)[0]
    tape = paired(
        range(model.tape.policy.shape[1]), cfg["check_paths"] // 2, cfg["seed"]
    )
    check = standard_prices(x, model.regime, quotes, tape)
    for i, q in enumerate(quotes):
        control = long_price(
            engine_for(x, model.regime, q),
            q.state,
            q.grid,
            q.contract,
            x[14],
            cfg["seed"] + 100 + i,
        )
        yield dict(
            date=q.state.as_of,
            pay=q.contract.fixed[-1].pay,
            market=q.market,
            scale=q.scale,
            search=original[i],
            check=check[i],
            **control,
            converged=control["se_bp"] < 0.5,
        )


def diagnostics(model, cfg):
    for bp in cfg["scales_bp"]:
        m = copy(model)
        m.scales = np.full_like(model.scales, bp * 1e-4)
        x = m.params if bp == cfg["scales_bp"][0] else m.optimize(m.params, m.free, 1)
        yield dict(
            scale_bp=bp,
            mae_bp=1e4 * np.mean(abs(m.prices(x)[0] - m.market)),
            **dict(zip(NAMES, x)),
        )


def profile(model):
    m = copy(model)
    for rho in [0.95, 0.98, 0.999]:
        for lk in [-1.25, -0.8, -0.4, 0.0]:
            x = m.params.copy()
            x[1], x[14] = rho, lk
            best = m.optimize(x, [i for i in m.free if i not in (1, 14)], 1)
            yield dict(
                rho=rho,
                lambda_k=lk,
                delta_nll=m.trials[0]["nll"] - sum(model.components["joint"]),
                mae_bp=1e4 * np.mean(abs(m.prices(best)[0] - m.market)),
            )


def validate_against_curves():
    """Reconcile against the previously frozen Block III cash flows."""

    def rows(path):
        with path.open() as f:
            return list(csv.DictReader(f))

    old = {
        r["date"]: r
        for r in rows(OUT.parent / "curves" / "realised_scenarios.csv")
        if r["provider_id"] == "93208"
    }
    train = rows(OUT / "repricing.csv")
    valid = [r for r in rows(OUT / "validation.csv") if r["model"] == "joint"]
    for r in train + valid:
        ref = old[r["date"]]
        if ref["pay"] != r["pay"] or float(ref["quote"]) != float(r["market"]):
            raise ValueError("Block III schedule or market mismatch")
    diff = max(
        abs(float(r["actual"]) - float(old[r["date"]]["realised_par"])) for r in valid
    )
    if diff > 1e-12:
        raise ValueError("Block III realised coupon mismatch")
    carry = np.mean(np.abs(np.diff([float(r["market"]) for r in valid]))) * 1e4
    return dict(
        train=len(train),
        validation=len(valid),
        max_realised_diff=diff,
        carry_next_bp=carry,
        n_next=len(valid) - 1,
    )


def reports(s, model, validation, archive):
    cfg = s.config["joint"]
    evaluate(s, model, validation, archive)
    write("repricing", reprice(model, cfg))
    write("audit", [validate_against_curves()])
    write("sensitivity", diagnostics(model, cfg))
    write("profile", profile(model))


def synthetic_hw(cfg):
    """Simulated weekly transitions. The last anchor is outside the likelihood."""
    rng = np.random.default_rng([cfg["seed"], 7])
    tau = np.array([1 / 12, 0.25, 0.5, 1.0, 2.0, 3.0])
    true = HWCheck(cfg["hw_noise_bp"], a=0.65, sigma=0.012, lambda0=-0.3)

    def curve(d, y):
        return ZeroCurve(d, tau, -tau * y, index="synthetic", collateral="synthetic")

    curves = [curve(date(2000, 1, 7), 0.1)]
    for _ in range(208):
        prev = curves[-1]
        d = prev.as_of + timedelta(days=7)
        mu, cov = true.forecast(prev, d, tau[:-1])
        y = rng.multivariate_normal(mu, cov)
        curves.append(curve(d, np.r_[y, 0.10]))
    model = HWCheck(cfg["hw_noise_bp"]).fit(curves[:157])
    errors = []
    for c, nxt in zip(curves[156:], curves[157:]):
        mu, cov = model.forecast(c, nxt.as_of, tau[:-1])
        errors.extend(mu + nxt.logs[1:-1] / tau[:-1])
    return dict(
        source="synthetic",
        train=model.n_transitions,
        test=len(curves) - 157,
        noise_bp=cfg["hw_noise_bp"],
        true_a=true.a,
        true_sigma=true.sigma,
        true_lambda0=true.lambda0,
        a=model.a,
        sigma=model.sigma,
        lambda0=model.lambda0,
        mae_bp=1e4 * np.mean(np.abs(errors)),
        premium_1y_bp=1e4 * model.premium(curves[156], 1.0),
    )


def intervals(model, cfg):
    with (OUT / "bootstrap.csv").open() as f:
        rows = list(csv.DictReader(f))
    if len(rows) != cfg["bootstrap"] or not all(r["success"] == "True" for r in rows):
        raise ValueError("Incomplete bootstrap")
    for i in model.free:
        lo, med, hi = np.quantile(
            [float(r[NAMES[i]]) for r in rows], [0.025, 0.5, 0.975]
        )
        yield dict(
            parameter=NAMES[i],
            estimate=model.params[i],
            lo=lo,
            median=med,
            hi=hi,
            n=len(rows),
        )


def contrasts(cfg):
    """Paired moving blocks of seven successive observations, covering a full 1M horizon."""
    with (OUT / "validation.csv").open() as f:
        rows = list(csv.DictReader(f))

    def losses(name):
        return np.abs(
            np.array(
                [
                    [float(r[k]) for k in ("realised_bp", "quote_bp")]
                    for r in rows
                    if r["model"] == name
                ]
            )
        )

    dates = [r for r in rows if r["model"] == "joint"]
    n = len(dates)
    block = 7
    if n < 2 * block or any(
        date.fromisoformat(dates[i + block - 1]["date"])
        < date.fromisoformat(dates[i]["pay"])
        for i in range(n - block + 1)
    ):
        raise ValueError("Check overlap and sample size")
    rng = np.random.default_rng([cfg["seed"], 8])
    starts = rng.integers(0, n - block + 1, size=(10000, int(np.ceil(n / block))))
    ix = (starts[:, :, None] + np.arange(block)).reshape(len(starts), -1)[:, :n]
    for base in ("constant", "physical", "two_step"):
        diff = losses("joint") - losses(base)
        for k, v in zip(
            ("realised", "quote", "sum"), [diff[:, 0], diff[:, 1], diff.sum(1)]
        ):
            lo, hi = np.quantile(v[ix].mean(1), [0.025, 0.975])
            yield dict(
                base=base, loss=k, n=n, block=block, delta_bp=v.mean(), lo=lo, hi=hi
            )


if __name__ == "__main__":
    store = DataStore()
    cfg = store.config["joint"]
    model, validation, archive = fit(store)
    reports(store, model, validation, archive)
    write("contrasts", contrasts(cfg))
    bootstrap(model, cfg)
    write("intervals", intervals(model, cfg))
    write("hw_synthetic", [synthetic_hw(cfg)])
