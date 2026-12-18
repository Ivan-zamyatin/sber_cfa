"""Replay the reviewed research snapshot and draw the article at print size."""

import hashlib
import json
from types import SimpleNamespace
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import dates, font_manager
import numpy as np
import pandas as pd
from analysis import HERE, OUT, sample, results, Y, H

ROOT = HERE.parent
SHA = "6828c6e34a179353fa4faa7edb089a87f637b995c821b49b1d8e487b795a6887"


def verify(x, y):
    if isinstance(x, dict):
        assert x.keys() == y.keys()
        for k in x:
            verify(x[k], y[k])
    elif isinstance(x, list):
        for a, b in zip(x, y, strict=True):
            verify(a, b)
    elif isinstance(x, (int, float)):
        np.testing.assert_allclose(x, y, rtol=1e-6, atol=1e-6)
    else:
        assert x == y


def replay():
    raw = (ROOT / "research.ipynb").read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError("Review updated notebook before executing it")
    env = {"__name__": "__main__"}
    for i, cell in enumerate(json.loads(raw)["cells"]):
        if cell["cell_type"] != "code":
            continue
        code = "".join(cell["source"])
        # Keep all numerical operations. Suppress UI and redirect the final export.
        code = code.replace(
            "from IPython.display import display, Markdown",
            "display=lambda *args:None\nMarkdown=str",
        )
        code = code.replace("plt.show()", 'plt.close("all")')
        code = code.replace("OUT=ROOT/'outputs/research'", "OUT=ROOT/'report/build'")
        exec(compile(code, f"research.ipynb:{i}", "exec"), env)
    verify(
        json.loads((ROOT / "outputs/research/metrics.json").read_text()),
        json.loads((OUT / "metrics.json").read_text()),
    )
    for key, frame in env["case"].items():
        archived = pd.read_csv(ROOT / "outputs/research/case" / (key + ".csv"))
        current = pd.read_csv(OUT / "case" / (key + ".csv"))
        pd.testing.assert_frame_equal(archived, current, rtol=1e-6, atol=1e-6)
    print("Notebook checks and archived metrics verified")
    return SimpleNamespace(**env)


NAVY, GOLD, GRAY = "#14396D", "#A7481B", "#52687A"
WIDTH = 165 / 25.4


def style():
    font = "Times New Roman"
    font_manager.findfont(font, fallback_to_default=False)
    plt.rcdefaults()
    plt.rcParams.update(
        {
            "font.family": font,
            "font.size": 10.5,
            "pdf.fonttype": 42,
            "text.color": NAVY,
            "xtick.color": GRAY,
            "ytick.color": GRAY,
            "axes.labelcolor": GRAY,
            "axes.spines.top": False,
            "axes.spines.bottom": False,
            "axes.spines.left": False,
            "axes.spines.right": False,
            "axes.axisbelow": True,
            "xtick.major.size": 0,
            "ytick.major.size": 0,
            "axes.titleweight": "bold",
            "axes.titlesize": 10,
            "axes.titlecolor": NAVY,
            "grid.color": "#DAE0E7",
            "grid.linewidth": 0.55,
            "lines.linewidth": 1.55,
            "legend.frameon": False,
            "legend.fontsize": 9,
            "legend.handlelength": 1.6,
            "legend.columnspacing": 1.35,
            "axes.unicode_minus": False,
        }
    )


def page(names, height=2.12):
    fig, aa = plt.subplots(
        1, len(names), figsize=(WIDTH, height), squeeze=False, layout="constrained"
    )
    fig.set_constrained_layout_pads(w_pad=0.04, h_pad=0.035, wspace=0.07)
    for ax, name in zip(aa[0], names):
        ax.grid(axis="y")
        ax.set_title(name, loc="left", pad=6)
        ax.margins(x=0.025, y=0.10)
    return fig, *aa[0]


def legend(ax, n=2):
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.01), ncol=n, borderaxespad=0)


def save(f, name):
    f.savefig(OUT / f"paper-{name}.pdf", metadata={"CreationDate": None})
    plt.close(f)


def line(ax, x, y, i, label):
    ax.plot(x, y, color=[NAVY, GOLD, GRAY][i], ls=["-", "--", ":"][i], label=label)


def yearly(ax, step=1):
    ax.xaxis.set_major_locator(dates.YearLocator(step))
    ax.xaxis.set_major_formatter(dates.DateFormatter("%Y"))


def main(b):
    style()
    f, a, c = page(["Средний дефицит, трлн руб.", "RUONIA минус КС, б.п."], 1.97)
    for ax, v in [(a, b.p26.deficit_trn), (c, b.p26.ruonia_spread_bp)]:
        ax.bar(np.arange(11), v, width=0.68, color=NAVY)
        ax.set_xticks(range(11), list("ЯФМАМИИАСОН"))
        ax.axhline(0, color=GRAY, lw=0.65)
    c.axhline(b.h2_mean, color=GOLD, ls="--")
    a.set_yticks(range(5))
    save(f, "pu")

    f, a = page([""], 1.94)
    z = np.linspace(-0.10, 0.15, 151)
    for i, lim in enumerate([np.inf, 0.005]):
        line(
            a,
            z * 100,
            (b.segment_scenario(z, lim)[2] - 0.15) * 1e4,
            i,
            ["Свободный переток", "Лимит 0,5%"][i],
        )
    a.axhline(0, color=GRAY, lw=0.65)
    a.set_ylabel("Спред, б.п.")
    a.set_xlabel("Совокупный дефицит, % усредняемых резервов")
    legend(a)
    save(f, "segment")

    f, a, c = page(
        ["Недельная перекладка, % годовых", "Ошибка прогноза спреда, б.п."], 2.08
    )
    a.hist(b.cost, bins=42, color=NAVY, weights=np.full(len(b.cost), 100 / len(b.cost)))
    a.axvline(np.quantile(b.cost, 0.95), color=GOLD, ls="--")
    a.set_ylabel("Доля путей, %")
    c.plot(
        b.sp[b.sp.model == "Ликвидность"].set_index("date").error.rolling(30).mean(),
        color=NAVY,
        lw=1,
    )
    c.axhline(0, color=GOLD, ls="--")
    yearly(c, 2)
    save(f, "cost")

    f, a = page([""], 1.99)
    g = b.cp[b.cp.h == 3].pivot(index="date", columns="model", values="prediction")
    actual = b.cp[b.cp.h.eq(3) & b.cp.model.eq("OIS")].set_index("date").actual
    for i, (label, v) in enumerate(
        [
            ("Факт", actual),
            ("Прогноз с ROISfix", g.OIS),
            ("Прогноз без кривой", g["Без кривой"]),
        ]
    ):
        line(a, g.index, v * 100, i, label)
    yearly(a)
    legend(a, 3)
    a.set_ylabel("% годовых")
    save(f, "forecast")

    f, a = page([""], 1.95)
    for i, j in enumerate([3, 11, 39]):
        line(
            a,
            b.acm.dates,
            b.acm.history["premium_eh"][:, j] * 1e4,
            i,
            ["1 год", "3 года", "10 лет"][i],
        )
    yearly(a, 3)
    legend(a, 3)
    a.set_ylabel("Премия, б.п.")
    save(f, "term")

    f, a = page(["Разность откликов, б.п. на 1 п.п. изменения базы"], 1.85)
    a.grid(False)
    a.grid(axis="x")
    a.axvline(0, color=GRAY, lw=0.8)
    for j, r in enumerate(b.h3_table.itertuples()):
        x = r.difference_pp_per_pp * 100
        a.errorbar(
            x,
            j,
            xerr=[[x - r.lo * 100], [r.hi * 100 - x]],
            fmt="o",
            ms=5,
            capsize=3,
            color=GOLD if r.p_Holm < 0.05 else NAVY,
        )
        a.text(
            1.02,
            j,
            ("%+.1f" % x).replace(".", ","),
            transform=a.get_yaxis_transform(),
            va="center",
        )
    a.set_yticks(
        range(4),
        [
            "Вклады населения",
            "Кредиты населению",
            "Депозиты компаний",
            "Кредиты компаниям",
        ],
    )
    a.set_ylim(3.5, -0.5)
    a.set_xlim(-65, 65)
    save(f, "products")

    f, a, c = page(["Кредиты населения, б.п.", "Вклады населения, б.п."], 1.85)
    for ax, col in zip([a, c], ["loan_bp", "deposit_bp"]):
        for i, k in enumerate(["EH", "TP"]):
            z = b.case["retail"].query('mode=="monthly" and shock==@k')
            line(ax, z.month, z[col], i, k + " +100 б.п.")
        ax.axhline(0, color=GRAY, lw=0.6)
        ax.set_xticks([1, 3, 6, 9, 12])
        ax.set_xlabel("Месяц после шока")
        ax.legend(loc="upper left", fontsize=8)
    save(f, "alm")

    _, panel, _ = sample()
    for mode in ["rolling", "regimes"]:
        f, a, c = page(Y[:2], 2.08)
        for ax, k in zip([a, c], Y):
            cuts = b.case["regimes"].query("asset==@k")
            if mode == "rolling":
                z = b.case["rolling"].query("asset==@k")
                ax.fill_between(z.end, z.lo, z.hi, color=NAVY, alpha=0.16, lw=0)
                ax.plot(z.end, z.beta, color=NAVY)
                ax.set_ylim(20, 115)
                ax.axhline(100, color=GRAY, lw=0.8, ls="--")
                for t in cuts.start:
                    if t >= z.end.min():
                        ax.axvline(t, color=GOLD, lw=0.9, ls=":")
                yearly(ax)
            else:
                s = panel[k] - panel.k
                ax.plot(s.index, s, color="#849BBB", lw=0.48)
                ax.step(
                    [*cuts.start, s.index[-1]],
                    [*cuts.spread, cuts.spread.iloc[-1]],
                    where="post",
                    color=GOLD,
                    lw=2,
                )
                for t in cuts.start.iloc[1:]:
                    ax.axvline(t, color=GOLD, lw=0.9, ls=":")
                ax.set_ylim(-120, 200)
                yearly(ax, 2)
            ax.set_ylabel("Б.п.")
        save(f, mode)


def supplement(b):
    _, panel, events = sample()
    coef, _ = results(events)
    f, aa = plt.subplots(3, 1, figsize=(WIDTH, 4.36), layout="constrained", sharex=True)
    for ax in aa:
        ax.grid(axis="y")
        for t in ["2022-02-28", "2023-08-15"]:
            ax.axvline(pd.Timestamp(t), color=GOLD, ls=":", lw=1.1)
    for i, key in enumerate(["k", "1Y", "10Y"]):
        s = panel[key].resample("W-FRI").last() / 100
        line(
            aa[0],
            s.index,
            s,
            i,
            ["Ключевая ставка", "ОФЗ на 1 год", "ОФЗ на 10 лет"][i],
        )
    aa[0].set_ylabel("% годовых")
    legend(aa[0], 3)
    for ax, k in zip(aa[1:], ["ruonia", "rusfar_on"]):
        ax.plot(b.on.index, (b.on[k] - b.on.key_rate) * 1e4, color=NAVY, lw=0.65)
        ax.set_title(k.split("_")[0].upper() + " минус ключевая ставка", loc="left")
        ax.set_ylabel("Б.п.")
        ax.set_ylim(-120, 200)
        ax.axhline(0, color=GRAY, lw=0.6)
    yearly(aa[-1])
    save(f, "timeline")
    f, aa = plt.subplots(2, 3, figsize=(WIDTH, 3.55), layout="constrained")
    for j, (ax, key) in enumerate(zip(aa.ravel()[[0, 1, 3, 4, 5]], Y)):
        df = coef[coef.asset == key]
        ax.fill_between(H, df.lo, df.hi, color=NAVY, alpha=0.15, lw=0)
        ax.plot(H, df.beta, "o-", ms=3.5, color=NAVY)
        ax.set_title(
            ["RUONIA", "RUSFAR", "ОФЗ на 1 год", "ОФЗ на 5 лет", "ОФЗ на 10 лет"][j],
            loc="left",
        )
        ax.set_xticks(H)
        ax.tick_params(axis="x", labelsize=8)
        ax.set_ylim((-20, 110) if j < 2 else (-30, 50))
        ax.grid(axis="y")
        ax.axhline(0, color=GRAY, lw=0.6)
    aa[0, 2].axis("off")
    aa[0, 2].text(
        0.04,
        0.9,
        "Отклик, б.п.\n\nОценка показана\nлинией, 95% ДИ\nвыделен полосой.",
        va="top",
    )
    save(f, "lp")
    f, a = page(["Отклик через пять общих торговых дат, б.п."], 2.12)
    a.grid(False)
    a.grid(axis="x")
    a.axvline(0, color=GRAY, lw=0.7)
    a.axvline(100, color=GOLD, ls="--")
    for i, r in enumerate(coef[coef.h == 5].itertuples()):
        a.errorbar(
            r.beta,
            i,
            xerr=[[r.beta - r.lo], [r.hi - r.beta]],
            fmt="o",
            capsize=3,
            color=NAVY,
        )
        a.text(
            1.02,
            i,
            ("%.1f   [%.1f,  %.1f]" % (r.beta, r.lo, r.hi))
            .replace(",  ", " … ")
            .replace(".", ","),
            va="center",
            transform=a.get_yaxis_transform(),
        )
    a.set_xlim(-25, 110)
    a.set_ylim(4.5, -0.5)
    a.set_yticks(
        range(5), ["RUONIA", "RUSFAR", "ОФЗ на 1 год", "ОФЗ на 5 лет", "ОФЗ на 10 лет"]
    )
    save(f, "summary")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    book = replay()
    main(book)
    supplement(book)
