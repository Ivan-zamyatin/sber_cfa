"""Generate or check the field dictionary against the pinned archive."""

import argparse
from pathlib import Path
from echo import DataStore

ROOT = Path(__file__).resolve().parents[1]
META = ROOT / "data/metadata"
VALUES = {
    "bank_assets": "Активы по выбранному методу, ₽",
    "bank_panel": "Валовой итог ITGAP, ₽",
    "collateral": "Цена с НКД либо плановая выплата, ₽ на бумагу",
    "collateral_stress": "Дефицит после шока, ₽",
    "gov_zero": "Опубликованная доходность в долях годовых",
    "liquidity": "Дефицит с поправкой на корсчета и УОР, ₽",
    "liquidity_factors": "Суммарный фактический поток, ₽",
    "overnight": "RUONIA, доля годовых",
    "policy": "Объявленная КС, доля годовых",
    "products": "Ставка новых операций, доля годовых",
    "repo_backtest": "Проценты за интервал, ₽ с округлением до копеек",
    "reserve_periods": "Средний спред RUONIA к КС, б.п.",
    "swaps": "Значение по quote_type, доля годовых",
}
RATES = set(
    "key_rate corridor_low corridor_high miacr ruonia min_rate q25 q75 max_rate rusfar_on rusfar_1m announced_rate rate rate_used mid bid ask".split()
)


def render():
    store = DataStore(ROOT / "data")
    terms = {}
    for line in (META / "field_meanings.txt").read_text(encoding="utf-8").splitlines():
        field, meaning = line.split(" ", 1)
        if field in terms or not meaning.strip():
            raise ValueError(field)
        terms[field] = meaning
    out = [
        "# Словарь полей ECHO " + store.version,
        "",
        "[Руководство](../README.md) · [Определения](field_meanings.txt) · [Генератор](../../scripts/dataset_docs.py)",
        "",
        "Число пустых значений относится ко всей таблице. Полностью пустые поля выделены жирным. Время в Europe/Moscow. Ключи приведены в порядке из config/base.yaml.",
        "",
        " · ".join(f"[{n}](#{n})" for n in store.tables),
    ]
    for name in store.tables:
        table = store.load(name)
        keys = store.config["keys"][name]
        out.extend(
            [
                "",
                f"## {name}",
                "",
                f"{len(table):,} строк · {table.num_columns} полей · [Сборка](../../scripts/build_{name}.py)".replace(
                    ",", " "
                ),
                "",
                "Ключ " + " + ".join(f"`{k}`" for k in keys),
                "",
                "| Поле | Тип Arrow | Пусто | Смысл и шкала |",
                "|---|---|---:|---|",
            ]
        )
        for f in table.schema:
            k = f.name
            meaning = terms[k]
            if k == "value":
                meaning = VALUES[name]
            if name == "repo_backtest" and k == "borrowed_rub":
                meaning = "Сумма привлечения по стратегии"
            if k.endswith("_rub"):
                meaning += ", ₽"
            if k in RATES:
                meaning += ", доля годовых"
            count = table[k].null_count
            if count == len(table):
                count = f"**{count}**"
            out.append(f"|`{k}`|`{f.type}`|{count}|{meaning}|")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    target = META / "dictionary.md"
    content = render()
    if args.check:
        if target.read_text(encoding="utf-8") != content:
            raise SystemExit("Stale dictionary")
    else:
        target.write_text(content, encoding="utf-8")
    print("Dictionary OK", content.count("|\x60") // 2)
