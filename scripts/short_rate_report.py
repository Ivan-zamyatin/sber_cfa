"""Small self-contained SVG diagnostics, no browser or plotting dependency."""

import numpy as np
from echo import SegmentModel, Regime


def charts(pu, losses):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="1110" viewBox="0 0 1040 1110"><rect width="100%" height="100%" fill="white"/><g font-family="Arial,sans-serif" fill="#192e49">'
    ]

    def label(x, y, text, size=14, color="#192e49"):
        parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}">{text}</text>'
        )

    def plot(y, title, lines, left, right):
        label(34, y, title, 19)
        colors = ["#047877", "#ca5628", "#5257ba"]
        lo = min(min(v) for v in lines.values())
        hi = max(max(v) for v in lines.values())
        for j in range(5):
            pos = y + 47 + j * 37
            label(15, pos + 4, f"{hi - (hi - lo) * j / 4:.2f}", 12)
            parts.append(f'<path d="M85 {pos}H995" stroke="#dee6ec"/>')
        for i, (name, values) in enumerate(lines.items()):
            label(85 + i * 300, y + 26, name, 14, colors[i])
            points = " ".join(
                f"{85 + j * 910 / (len(values) - 1):.2f},{y + 47 + 148 * (hi - v) / max(1e-12, hi - lo):.2f}"
                for j, v in enumerate(values)
            )
            parts.append(
                f'<polyline points="{points}" fill="none" stroke="{colors[i]}" stroke-width="1.7"/>'
            )
        label(85, y + 216, left)
        label(865, y + 216, right)

    label(34, 36, "ECHO   /   Короткая ставка и сегментация", 25)
    label(
        34,
        62,
        "Ретроспективный расчёт по утренним остаткам. Последние 19 ПУ исключены из сравнения.",
    )
    sample = [r for row in losses for r in pu[row["pu_id"]]]
    limits = np.linspace(0, 0.02, 101)
    values = [
        SegmentModel.evaluate(0.04, 0.14, 0.16, Regime(forward=x), 0.1) for x in limits
    ]
    plot(
        104,
        "Предельная цена и наблюдаемая ставка, % годовых",
        {
            name: [100 * r[k] for r in values]
            for name, k in [
                ("Группа L", "m_L"),
                ("Группа S", "m_S"),
                ("Смесь", "mixed_rate"),
            ]
        },
        "Лимит 0",
        "0,02 УОР",
    )
    plot(
        358,
        "Спред к ключевой ставке и границы коридора, б.п.",
        {
            name: [1e4 * (r[k] - r["key"]) for r in sample]
            for name, k in [
                ("RUONIA", "ruonia"),
                ("Нижняя", "low"),
                ("Верхняя", "high"),
            ]
        },
        sample[0]["start"],
        sample[-1]["start"],
    )
    last = pu[losses[-1]["pu_id"]]
    plot(
        612,
        "Накопленное исполнение ПУ, % требования по текущей УОР",
        {
            "Утренние остатки": [
                100
                * r["credited_sum"]
                / r["uor"]
                / (r["completed_days"] + r["remaining"])
                for r in last
            ],
            "Равномерное исполнение": [
                100 * r["completed_days"] / (r["completed_days"] + r["remaining"])
                for r in last
            ],
        },
        last[0]["start"],
        last[-1]["start"],
    )
    plot(
        866,
        "Средняя абсолютная ошибка по ПУ, б.п.",
        {
            name: [r[k] for r in losses]
            for name, k in [
                ("Свободный переток", "w0_Finf"),
                ("Лимит 0,005", "w0_F0.005"),
                ("Историческое среднее", "historical_mean"),
            ]
        },
        losses[0]["pu_id"][3:],
        losses[-1]["pu_id"][3:],
    )
    return "\n".join(parts + ["</g></svg>"])


def flow_summary(shocks, config):
    ids = sorted({r["pu_id"] for r in shocks})
    indices = np.random.default_rng(config["seed"]).integers(
        len(ids), size=(config["bootstrap"], len(ids))
    )
    for k in ("next_spread_bp", "next_iqr_bp", "next_claims_bn"):

        def group(negative):
            values = [
                [
                    r[k]
                    for r in shocks
                    if r["pu_id"] == pid
                    and r[k] is not None
                    and (r["flow_rub"] < 0) == negative
                ]
                for pid in ids
            ]
            count = np.array(list(map(len, values)))
            sums = np.array(list(map(sum, values)))
            return (
                count.sum(),
                sums.sum() / count.sum(),
                sums[indices].sum(1) / count[indices].sum(1),
            )

        n, x, a = group(True)
        m, y, b = group(False)
        lower, upper = np.quantile(a - b, [0.025, 0.975])
        yield dict(
            metric=k,
            negative_n=n,
            negative_mean=x,
            other_n=m,
            other_mean=y,
            diff=x - y,
            lower=lower,
            upper=upper,
        )
