"""Render only saved, quoted-year government nodes."""

import csv


def render(path):
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="490" viewBox="0 0 1000 490"><rect width="100%" height="100%" fill="white"/><g font-family="Arial,sans-serif">'
    ]

    def label(x, y, t, size=14, color="#25354c"):
        out.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}">{t}</text>'
        )

    label(45, 47, "КБД ОФЗ   /   " + rows[0]["date"], 25)
    label(45, 80, "Непрерывные ставки, % годовых")
    label(455, 80, "Бескупонная ставка", 16, "#047877")
    label(690, 80, "Форвард между узлами", 16, "#b84b26")

    def x(v):
        return 80 + float(v) ** 0.5 * 154

    def y(v):
        return 385 - (float(v) * 100 - 13) * 65

    for level in range(13, 18):
        pos = y(level / 100)
        label(40, pos + 5, level)
        out.append(f'<path d="M75 {pos}H930" stroke="#e2e8ee"/>')
    line = []
    for row in rows:
        a, b = x(row["start_year"]), x(row["end_year"])
        z, fwd = y(row["zero_cc"]), y(row["forward_cc"])
        out.append(
            f'<path d="M{a} {fwd}H{b}" stroke="#b84b26" stroke-width="3"/><circle cx="{b}" cy="{z}" r="4" fill="#047877"/>'
        )
        line.append(f"{b},{z}")
        label(b - 9, 414, f"{float(row['end_year']):g}", 12)
    out.append(
        f'<polyline points="{" ".join(line)}" stroke="#047877" stroke-width="2" fill="none"/>'
    )
    label(
        65,
        457,
        "Срок, лет. Шкала по квадратному корню из срока. Линия соединяет опорные точки.",
    )
    return "\n".join(out + ["</g></svg>"])
