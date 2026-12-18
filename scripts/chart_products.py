"""Render posterior responses from saved tables only."""

import csv

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FixedLocator
from run_products import OUT


def main():
    with (OUT / "responses.csv").open() as f:
        rows = [
            r
            for r in csv.DictReader(f)
            if r["case"] == "base" and r["experiment"] == "shock"
        ]
    fig, axes = plt.subplots(1, 3, figsize=(13.2, 5.1), sharey=True)
    fig.subplots_adjust(left=0.069, right=0.975, bottom=0.22, top=0.69, wspace=0.16)
    ink = "#182e40"
    fig.text(
        0.037,
        0.917,
        "Скорость переноса рыночной ставки",
        color=ink,
        weight="bold",
        fontsize=19,
    )
    fig.text(
        0.037,
        0.849,
        "Изменение ставки по новым сделкам в б.п. после постоянного повышения ориентира КБД на 1 п.п.",
        color=ink,
        fontsize=12,
    )
    cases = [
        ("households", "1_3y", "Физлица   /   1–3 года"),
        ("nonfinancial_corporations", "1_3y", "Компании   /   1–3 года"),
        ("nonfinancial_corporations", "91_180d", "Компании   /   91–180 дней"),
    ]
    for ax, (client, bucket, caption) in zip(axes, cases):
        for kind, name, color in [
            ("deposit", "Вклады и депозиты", "#007f77"),
            ("loan", "Кредиты", "#a44419"),
        ]:
            data = [r for r in rows if r["series"] == f"{client}.{kind}.{bucket}"]
            x, low, y, high = [
                [float(r[k]) for r in data] for k in ("h", "lo", "median", "hi")
            ]
            ax.fill_between(x, low, high, color=color, alpha=0.12, lw=0)
            ax.plot(x, y, marker="o", ms=4, color=color, label=name, lw=2.2)
        ax.set_title(caption, color=ink, loc="left", weight="bold", fontsize=12, pad=14)
        ax.set_xlabel("Месяцы после повышения", color=ink, labelpad=9)
        ax.grid(axis="y", color="#dce4e8", lw=0.8)
        ax.set_axisbelow(True)
        ax.set_xlim(-0.4, 24.5)
        ax.xaxis.set_major_locator(FixedLocator([0, 3, 6, 12, 18, 24]))
        ax.tick_params(length=0, pad=6, colors=ink)
        for side in ax.spines.values():
            side.set_visible(False)
    axes[0].set_ylim(bottom=-5)
    axes[0].set_yticks(range(0, 161, 40))
    fig.legend(
        *axes[0].get_legend_handles_labels(),
        loc="upper right",
        bbox_to_anchor=(0.98, 0.978),
        frameon=False,
        ncol=2,
    )
    fig.text(
        0.037,
        0.04,
        "Линии показывают медианы, заливка — 90%-е интервалы. Данные за январь 2014 — июнь 2022. Месяц 0 — момент повышения.",
        fontsize=10,
        color="#455b6a",
    )
    fig.savefig(OUT / "responses.png", dpi=130)
    plt.close(fig)


if __name__ == "__main__":
    main()
