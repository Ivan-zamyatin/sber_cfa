"""Plot the persisted control diagnostics without loading or fitting any model."""

import csv
import json
from pathlib import Path
from datetime import date


def render(root):
    def read(name):
        with (root / name).open(encoding="utf-8") as f:
            return list(csv.DictReader(f))

    run = json.loads((root / "run.json").read_text())
    if run["status"] not in ("converged", "path_cap"):
        raise ValueError("Invalid run")
    cfg = run["config"]
    rows = [r for r in read("curves.csv") if r["scenario"] == "limited"]
    history = read("convergence.csv")
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="980" height="675" viewBox="0 0 980 675"><rect width="100%" height="100%" fill="#fafbfc"/><g font-family="Arial,sans-serif">'
    ]
    ink, teal, blue, orange = "#182c45", "#04756b", "#425ab3", "#b84018"

    def text(x, y, t, size=14, color=ink, anchor="start"):
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{color}">{t}</text>'
        )

    def line(x, y, x2, y2, c="#dce2e7", w=1):
        parts.append(f'<path d="M{x} {y}L{x2} {y2}" stroke="{c}" stroke-width="{w}"/>')

    def fmt(x):
        return f"{x:.2f}".replace(".", ",")

    text(46, 45, "ECHO   /   Сценарная срочная премия", 25)
    text(
        46,
        76,
        f"Срез {cfg['as_of']}    ·    Лимит {cfg['forward_limit']} УОР    ·    λk = {cfg['lambda_k_scenario']}    ·    λz = {cfg['lambda_z']}",
        16,
    )
    text(46, 121, "Вклад в премию, б.п.", 18)
    for x, label, c in [
        (350, "Сдвиг меры", blue),
        (552, "Выпуклость", orange),
        (770, "Итого", teal),
    ]:
        text(x, 121, label, 16, c)
    largest = max(abs(float(r["term_premium"]) * 1e4) for r in rows) or 1
    for i, r in enumerate(rows):
        y = 157 + i * 39
        line(46, y + 11, 935, y + 11)
        text(48, y, date.fromisoformat(r["maturity"]).strftime("%d.%m.%Y"), 16)
        for key, x, color in [
            ("risk_shift", 350, blue),
            ("convexity", 552, orange),
            ("term_premium", 770, teal),
        ]:
            v = float(r[key]) * 1e4
            text(x, y, fmt(v if abs(v) >= 0.005 else 0), 16, color)
        line(
            268,
            y - 6,
            268 + 55 * float(r["term_premium"]) * 1e4 / largest,
            y - 6,
            teal,
            6,
        )
    text(46, 378, "Максимальная стандартная ошибка par-ставок, б.п.", 18)
    levels = sorted({int(r["n_paths"]) for r in history})
    error = [
        max(float(r["max_se_bp"]) for r in history if int(r["n_paths"]) == n)
        for n in levels
    ]
    target = cfg["tolerance_bp"]

    def pos(e):
        return 566 - 135 * e / max(max(error), target)

    line(85, pos(target), 905, pos(target), orange, 1.5)
    text(205, pos(target) - 10, "Порог " + fmt(target), 13, orange, "end")
    line(85, 566, 905, 566)
    prev = 116
    for i, (n, e) in enumerate(zip(levels, error)):
        x = 116 + 750 * i / max(1, len(levels) - 1)
        if i:
            line(prev, pos(error[i - 1]), x, pos(e), blue, 2)
        parts.append(f'<circle cx="{x}" cy="{pos(e)}" r="5" fill="{blue}"/>')
        text(x, 592, f"{n:,}".replace(",", " "), 14, ink, "middle")
        text(x, pos(e) - 14, fmt(e), 14, blue, "middle")
        prev = x
    text(
        46,
        634,
        "По горизонтали — число траекторий на сценарий. Проверяются все сроки и модельный своп с лагом.",
    )
    return "\n".join(parts + ["</g></svg>"])


if __name__ == "__main__":
    root = Path("outputs/paths")
    (root / "diagnostics.svg").write_text(render(root), encoding="utf-8")
