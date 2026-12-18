"""Generate vector illustrations from the pinned study and event sample."""

import hashlib
import json
import sys
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd
import numpy as np
from analysis import HERE, OUT, sample, results, load, Y

sys.path.insert(0, str(HERE.parent / "src"))
from echo import DataStore
from echo.acm import ACM

teal, ink, blue, rust, grey, grid = (
    "#00766C",
    "#122D43",
    "#38629B",
    "#B74622",
    "#4C6576",
    "#DBE3E7",
)
colors = [teal, blue, rust, ink, "#76508C"]
labels = ["RUONIA", "RUSFAR", "ОФЗ · 1 год", "ОФЗ · 5 лет", "ОФЗ · 10 лет"]
plt.rcParams.update(
    {
        "pdf.fonttype": 42,
        "font.size": 9,
        "axes.labelcolor": grey,
        "text.color": ink,
        "xtick.color": grey,
        "ytick.color": grey,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.spines.bottom": False,
        "xtick.major.size": 0,
        "ytick.major.size": 0,
        "axes.axisbelow": True,
        "grid.color": grid,
        "grid.linewidth": 0.6,
        "legend.frameon": False,
        "axes.titleweight": "bold",
        "axes.titlesize": 10,
        "lines.linewidth": 1.7,
    }
)


def save(fig, key):
    fig.savefig(
        OUT / (key + ".pdf"),
        bbox_inches="tight",
        pad_inches=0.05,
        metadata={"CreationDate": None},
    )
    plt.close(fig)


def comma(n):
    return f"{n:.1f}".replace(".", ",")


def forest(frame, names, limit, ticks, key, ref=None):
    fig, ax = plt.subplots(figsize=(6, 1.8))
    ax.set_yticks(range(len(names)), names)
    ax.set_xlim(*limit)
    ax.set_xticks(ticks)
    ax.grid(axis="x")
    ax.axvline(0, color=grey, lw=1)
    if ref:
        ax.axvline(ref, color=grey, lw=1, ls="--")
    ax.set_ylim(len(names) - 0.5, -0.5)
    for i, r in enumerate(frame.itertuples()):
        color = teal if r.lo > 0 else blue
        ax.errorbar(
            r.beta,
            i,
            xerr=[[r.beta - r.lo], [r.hi - r.beta]],
            fmt="o",
            ms=6,
            capsize=4,
            lw=2,
            color=color,
        )
        ax.text(
            1.02,
            i,
            comma(r.beta) + "   [" + comma(r.lo) + "  /  " + comma(r.hi) + "]",
            transform=ax.get_yaxis_transform(),
            va="center",
            color=color,
            fontsize=9,
        )
    save(fig, key)


def timeline(on, panel):
    fig, axes = plt.subplots(
        3, 1, sharex=True, figsize=(7.1, 4.35), gridspec_kw={"hspace": 0.50}
    )
    for i, ax in enumerate(axes):
        ax.grid(axis="y")
        ax.axvline(pd.Timestamp("2022-02-28"), color=rust, ls=":", lw=1)
        ax.axvline(pd.Timestamp("2023-08-15"), color=rust, ls=":", lw=1)
        if i == 0:
            curves = panel[["k", "1Y", "5Y", "10Y"]].div(100).resample("W-FRI").last()
            for col, name, color in zip(
                curves,
                ["Ключевая ставка", "ОФЗ 1 год", "ОФЗ 5 лет", "ОФЗ 10 лет"],
                [ink, teal, blue, rust],
            ):
                ax.plot(curves[col], label=name, color=color, lw=1.35)
            ax.legend(
                loc="lower left",
                bbox_to_anchor=(0, 1.01),
                ncol=4,
                fontsize=8,
                borderaxespad=0,
            )
            ax.set_ylabel("% годовых")
        else:
            name = Y[i - 1]
            spread = on[name] - on.k
            ax.plot(spread, color=colors[i - 1], lw=0.65)
            ax.axhline(0, color=grey, lw=0.8)
            ax.set_title(name + " минус ключевая ставка", loc="left", fontsize=9, pad=3)
            ax.set_ylabel("б.п.")
            ax.set_ylim(-120, 200)
            ax.set_yticks([-100, 0, 100, 200])
    ax.set_xlim(pd.Timestamp("2019-01-01"), on.index[-1])
    ax.xaxis.set_major_locator(mdates.YearLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    save(fig, "timeline")


def response(coef):
    fig, axes = plt.subplots(
        2, 3, figsize=(7.25, 4.1), gridspec_kw={"hspace": 0.61, "wspace": 0.28}
    )
    for i, (y, ax) in enumerate(zip(Y, axes.ravel()[[0, 1, 3, 4, 5]])):
        sub = coef[coef.asset == y]
        ax.set_title(labels[i], loc="left")
        ax.set_xticks(sub.h, fontsize=8, labels=sub.h)
        ax.set_ylim((-20, 116) if i < 2 else (-30, 50))
        ax.set_yticks([0, 50, 100] if i < 2 else [-20, 0, 20, 40])
        ax.grid(axis="y")
        ax.axhline(0, color=grey, lw=0.7)
        ax.fill_between(sub.h, sub.lo, sub.hi, color=colors[i], alpha=0.16, lw=0)
        ax.plot(sub.h, sub.beta, "o-", color=colors[i], ms=4)
    axes[0, 2].axis("off")
    axes[0, 2].text(
        0.03,
        0.93,
        "Отклик, б.п.",
        transform=axes[0, 2].transAxes,
        va="top",
        weight="bold",
    )
    axes[0, 2].text(
        0.03,
        0.72,
        "Точки — оценки\nПолоса — 95% ДИ\n\nПо горизонтали — дни\nс даты объявления",
        transform=axes[0, 2].transAxes,
        va="top",
        fontsize=9,
        color=grey,
        linespacing=1.4,
    )
    save(fig, "lp")


def liquidity():
    pu = load("reserve_periods", "start_date").loc["2026"]
    pu = pu[pu.status.eq("closed")]
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.1), gridspec_kw={"wspace": 0.23})
    for ax, v, label, color in zip(
        axes,
        [pu.avg_deficit_rub / 1e12, pu.ruonia_spread_bp],
        ["Дефицит сектора, трлн руб.", "RUONIA минус КС, б.п."],
        [blue, teal],
    ):
        ax.set_title(label, loc="left")
        ax.bar(np.arange(len(v)), v, color=color, width=0.71)
        ax.set_xticks(np.arange(len(v)), pu.index.strftime("%m"), fontsize=8)
        ax.grid(axis="y")
        ax.axhline(0, color=grey, lw=0.8)
    save(fig, "pu")


def forecast(m):
    scores = pd.DataFrame(m["H1"]["scores"])
    fig, ax = plt.subplots(figsize=(7.2, 2.1))
    for j, (model, color) in enumerate(
        zip(["КС + спред", "Без кривой", "OIS"], [teal, blue, rust])
    ):
        sub = scores.loc[scores.model == model]
        xx = np.arange(3) + 0.24 * (j - 1)
        ax.bar(xx, sub.MAE, 0.22, color=color, label=model)
        for x, v in zip(xx, sub.MAE):
            ax.text(x, v + 10, comma(v), ha="center", fontsize=8)
    ax.set_xticks(
        range(3),
        ["3 месяца   ·   65 прогнозов", "6 месяцев   ·   59", "12 месяцев   ·   47"],
    )
    ax.set_ylim(0, 535)
    ax.grid(axis="y")
    ax.legend(loc="upper left")
    ax.set_ylabel("MAE, б.п.")
    save(fig, "forecast")


def term(store):
    fit = ACM().fit(store.load("gov_zero"), n_factors=2)
    assert np.isclose(fit.history["premium_eh"][-1, 11] * 1e4, 259.6934)
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.65), gridspec_kw={"wspace": 0.25})
    for field, label, c in zip(
        ["actual_yield", "fitted_yield", "physical_average"],
        ["КБД", "Модель", "Ожидания"],
        [ink, teal, rust],
    ):
        axes[0].plot(
            np.arange(1, 41) / 4, fit.history[field][-1] * 100, label=label, color=c
        )
    for j, c in zip([3, 11, 39], [blue, teal, rust]):
        axes[1].plot(
            fit.dates,
            fit.history["premium_eh"][:, j] * 1e4,
            lw=1.2,
            color=c,
            label=["1 год", "3 года", "10 лет"][[3, 11, 39].index(j)],
        )
    for ax, title in zip(axes, ["Кривая на 30.09.2026, %", "Премия за срок, б.п."]):
        ax.set_title(title, loc="left", pad=24)
        ax.grid(axis="y")
        ax.legend(
            ncol=3,
            loc="lower left",
            bbox_to_anchor=(0, 1),
            fontsize=7.6,
            handlelength=1.1,
            columnspacing=1,
            borderaxespad=0,
        )
    axes[0].set_xlabel("Срок, лет")
    axes[1].xaxis.set_major_locator(mdates.YearLocator(5))
    axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    save(fig, "term")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    root = HERE.parent
    store = DataStore(root / "data")
    store.validate()
    for path, sha in [
        (
            "research.ipynb",
            "6828c6e34a179353fa4faa7edb089a87f637b995c821b49b1d8e487b795a6887",
        ),
        (
            "outputs/research/metrics.json",
            "8a6dfdccc96dc6aeeed72e32b331d13a3dff158b000068129ff16f3be5de881d",
        ),
    ]:
        if hashlib.sha256((root / path).read_bytes()).hexdigest() != sha:
            raise ValueError(
                f"{path} changed. Review the report before updating the snapshot."
            )
    m = json.loads((root / "outputs/research/metrics.json").read_text())
    assert all(m["checks"].values())
    on, panel, events = sample()
    coef, shifts = results(events)
    assert len(panel) == 1844 and events.date.nunique() == 52
    forest(
        coef[coef.h == 5],
        labels,
        (-25, 110),
        [-20, 0, 20, 40, 60, 80, 100],
        "summary",
        100,
    )
    timeline(on, panel)
    response(coef)
    liquidity()
    forecast(m)
    term(store)
    contrast = pd.DataFrame(m["H3"]["contrasts"]).rename(
        columns={"difference_pp_per_pp": "beta"}
    )
    forest(
        contrast[["beta", "lo", "hi"]] * 100,
        [
            "Вклады населения",
            "Кредиты населению",
            "Депозиты компаний",
            "Кредиты компаниям",
        ],
        (-65, 65),
        [-60, -30, 0, 30, 60],
        "h3",
    )
