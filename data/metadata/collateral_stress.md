# Стресс обеспечения ОФЗ на 13 декабря 2024 года

Каждая строка — отдельный сценарий привлечения 1 млрд рублей под один выпуск. Ключ — instrument_id, value_date, funding_rub, clean_shock, haircut_assumption. Цены закрытия TQOB и НКД ACCINT взяты из collateral.parquet. Входные сценарии — raw/collateral/ofz_collateral_csv.zip, файл stress.csv. vintage — SHA-256 архива, base_sha256 — SHA-256 базовой таблицы. status = scenario, snapshot_only = true. Время публикации неизвестно.

* base_clean_pct задан в процентах номинала. clean_shock — относительное изменение чистой цены (0, −0,05, −0,10), haircut_assumption — условный дисконт (0,10, 0,20, 0,30).
* stress_dirty_exact_rub = (base_dirty_rub − base_accrued_rub) × (1 + clean_shock) + base_accrued_rub. НКД остаётся постоянным.
* capacity_exact_rub = stress_dirty_exact_rub × (1 − haircut_assumption). Округлённые поля stress_dirty_rub и capacity_per_bond_rub предназначены для отображения. Использование округлённой ёмкости в расчёте меняет количество в 12 из 18 случаев.
* required_qty — округлённое вверх отношение funding_rub к capacity_exact_rub. unshocked_min_qty — аналогичный минимум при исходной цене и том же дисконте. additional_qty — разность этих количеств.
* value = stress_shortfall_rub — положительная часть разницы между целью фондирования и стоимостью исходного минимального количества после шока и дисконта. headroom_after_topup_rub — запас после увеличения количества до required_qty. Денежные итоги округлены до копеек по ROUND_HALF_UP.
* min_stress_market_value_rub — цель фондирования, делённая на единицу минус дисконт, до округления количества. required_base_market_value_rub — стоимость required_qty по исходной грязной цене.

Дисконт и количество бумаг не подтверждены данными участника. Лимиты, комиссии, другие позиции и правила маржирования не моделируются. Строки нельзя суммировать как портфель.

Сборка — `python scripts/build_collateral_stress.py`. Независимая проверка — `python scripts/check_collateral_stress.py`. Запуск с PyArrow без -O. Контрольные расчёты по всем строкам доступны в collateral_stress_check.csv.
