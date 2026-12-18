# Словарь полей ECHO 1.0-rc1

[Руководство](../README.md) · [Определения](field_meanings.txt) · [Генератор](../../scripts/dataset_docs.py)

Число пустых значений относится ко всей таблице. Полностью пустые поля выделены жирным. Время в Europe/Moscow. Ключи приведены в порядке из config/base.yaml.

[bank_assets](#bank_assets) · [bank_groups](#bank_groups) · [bank_panel](#bank_panel) · [collateral](#collateral) · [collateral_stress](#collateral_stress) · [gov_zero](#gov_zero) · [liquidity](#liquidity) · [liquidity_factors](#liquidity_factors) · [overnight](#overnight) · [policy](#policy) · [products](#products) · [repo_backtest](#repo_backtest) · [reserve_periods](#reserve_periods) · [swaps](#swaps)

## bank_assets

18 279 строк · 30 полей · [Сборка](../../scripts/build_bank_assets.py)

Ключ `method` + `regnum` + `report_date` + `period_label` + `bank_name`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`method`|`string`|0|Метод измерения активов|
|`regnum`|`string`|12|Регистрационный номер организации, строковый ключ|
|`instrument_id`|`string`|12|Код инструмента или объекта измерения|
|`bank_name`|`string`|0|Название организации по источнику|
|`report_date`|`date32[day]`|40|Отчётная дата источника|
|`value_date`|`date32[day]`|40|Дата привязки строки для фильтра загрузчика|
|`period_label`|`string`|18239|Исходное обозначение отчётного периода|
|`zero_assets`|`bool`|0|Активы равны нулю|
|`publication_date`|`date32[day]`|14507|Дата раскрытия данных по архиву|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`snapshot_only`|`bool`|0|Данные зафиксированы снимком без полной истории версий|
|`value`|`int64`|0|Активы по выбранному методу, ₽|
|`assets_rub`|`int64`|0|Активы по выбранной методике, ₽|
|`unit`|`string`|0|Единица основного показателя value|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`source_member`|`string`|0|Имя файла внутри архива|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`source_rank`|`int64`|349|Место в исходном рейтинге|
|`source_check`|`string`|17930|Результат проверки у поставщика|
|`source_provider`|`string`|17930|Поставщик ряда|
|`source_location`|`string`|17930|Место значения в первоисточнике|
|`source_exclusion`|`string`|18261|Основание исключения из рейтинга|
|`source_nko`|`string`|4023|Маркер НКО в исходнике, строки True или False|
|`source_note`|`string`|14645|Примечание источника|
|`matches_bank_panel`|`bool`|40|Есть совпадение с итоговой панелью, признак известен постфактум|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**18279**|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**18279**|Время публикации при наличии подтверждения|

## bank_groups

730 строк · 15 полей · [Сборка](../../scripts/build_bank_groups.py)

Ключ `group_method` + `month_start` + `regnum`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`group_method`|`string`|0|Правило формирования группы|
|`month_start`|`date32[day]`|0|Первый день месяца применения состава|
|`regnum`|`string`|0|Регистрационный номер организации, строковый ключ|
|`bank_name`|`string`|0|Название организации по источнику|
|`report_date`|`date32[day]`|0|Отчётная дата источника|
|`publication_date`|`date32[day]`|0|Дата раскрытия данных по архиву|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`rank_observed`|`int64`|0|Ранг среди доступных кандидатов|
|`top5`|`bool`|0|Банк входит в первую пятёрку|
|`top10`|`bool`|0|Банк входит в первую десятку|
|`assets_rub`|`int64`|0|Активы по выбранной методике, ₽|
|`eligible_count`|`int64`|0|Число кандидатов для ранжирования|
|`matches_bank_panel`|`bool`|0|Есть совпадение с итоговой панелью, признак известен постфактум|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|

## bank_panel

15 706 строк · 58 полей · [Сборка](../../scripts/build_bank_panel.py)

Ключ `value_date` + `bank_id`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`zero_balance`|`bool`|0|Нулевой валовой баланс|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`bank_id`|`string`|0|Регистрационный номер организации в форме 101|
|`bank_name`|`string`|0|Название организации по источнику|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`value`|`int64`|0|Валовой итог ITGAP, ₽|
|`unit`|`string`|0|Единица основного показателя value|
|`assets_gross_rub`|`int64`|0|Балансовый итог ITGAP с внутрибанковскими расчётами, ₽|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`snapshot_only`|`bool`|0|Данные зафиксированы снимком без полной истории версий|
|`cbr_312_all_rub`|`int64`|152|Пассив 312, все валюты в рублёвом эквиваленте, ₽|
|`cbr_312_rub`|`int64`|14629|Рублёвый пассив 312, ₽|
|`cbr_329_all_rub`|`int64`|152|Пассив 329, все валюты в рублёвом эквиваленте, ₽|
|`cbr_329_rub`|`int64`|14629|Рублёвый пассив 329, ₽|
|`borrowed_loans_all_rub`|`int64`|152|Привлечённые межбанковские кредиты и депозиты, все валюты, ₽|
|`borrowed_resident_rub`|`int64`|14629|Рублёвое привлечение от резидентов на МБК, ₽|
|`borrowed_nonresident_rub`|`int64`|14629|Рублёвое привлечение от нерезидентов на МБК, ₽|
|`borrowed_loans_rub`|`int64`|14629|Привлечённые рублёвые кредиты и депозиты МБК, ₽|
|`borrowed_other_all_rub`|`int64`|152|Прочие привлечённые межбанковские средства, все валюты, ₽|
|`borrowed_other_rub`|`int64`|14629|Прочие привлечённые рублёвые средства МБК, ₽|
|`placed_loans_all_rub`|`int64`|152|Размещённые межбанковские кредиты и депозиты, все валюты, ₽|
|`placed_resident_rub`|`int64`|14629|Рублёвое размещение у резидентов на МБК, ₽|
|`placed_nonresident_rub`|`int64`|14629|Рублёвое размещение у нерезидентов на МБК, ₽|
|`placed_loans_rub`|`int64`|14629|Размещённые рублёвые кредиты и депозиты МБК, ₽|
|`placed_other_all_rub`|`int64`|152|Прочие размещённые межбанковские средства, все валюты, ₽|
|`placed_other_rub`|`int64`|14629|Прочие размещённые рублёвые средства МБК, ₽|
|`cbr_rub`|`int64`|14629|Рублёвое привлечение у ЦБ по пассивам 312 и 329, ₽|
|`cbr_deposits_312_rub`|`int64`|14629|Депозитная часть рублёвого пассива 312, ₽|
|`corr_cbr_rub`|`int64`|14629|Корсчёт 30102 в Банке России, ₽|
|`borrowed_rub`|`int64`|14629|Рублёвое привлечение на МБК, ₽|
|`placed_rub`|`int64`|14629|Рублёвое размещение на МБК, ₽|
|`cbr_share`|`double`|15272|Доля ЦБ в привлечении у ЦБ и на МБК|
|`net_lending_to_assets`|`double`|14629|Размещение минус привлечение МБК к валовым активам, доля|
|`assets_ex303_rub`|`int64`|152|Валовые активы за вычетом актива 303, ₽|
|`masked_section3_liabilities_rub`|`int64`|15554|Итог пассивов раздела 3 при сокращённом раскрытии, ₽|
|`masked_section3_assets_rub`|`int64`|15554|Итог активов раздела 3 при сокращённом раскрытии, ₽|
|`cbr_all_rub`|`int64`|152|Пассивы 312 и 329, все валюты, ₽|
|`asset_303_rub`|`int64`|152|Актив счёта 303, ₽|
|`asset_706_rub`|`int64`|152|Актив счёта 706, ₽|
|`asset_707_rub`|`int64`|152|Актив счёта 707, ₽|
|`asset_708_rub`|`int64`|152|Актив счёта 708, ₽|
|`is_bna`|`bool`|0|Банк непрофильных активов, номер 3279|
|`section3_overdue_317_rub`|`int64`|152|Просроченная задолженность по счёту 317, ₽|
|`section2_liabilities_rub`|`int64`|0|Пассивы раздела 2, ₽|
|`funding_joint_proxy_rub`|`int64`|152|Суммарная оценка привлечения у ЦБ, МБК и просрочки 317, ₽|
|`asset_measure`|`string`|0|Определение валового актива|
|`gross_rank`|`int64`|14|Ранг по положительным валовым активам на дату|
|`capital_status`|`string`|0|Итог сопоставления с формой 123|
|`capital_rub`|`int64`|41|Регуляторный капитал, форма 123, строка 000, ₽|
|`capital_source`|`string`|0|Источник капитала|
|`capital_vintage`|`string`|0|SHA-256 архива формы 123|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**15706**|Время публикации при наличии подтверждения|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**15706**|Время события по правилам сборки|

## collateral

2 352 строк · 38 полей · [Сборка](../../scripts/build_collateral.py)

Ключ `instrument_id` + `series_id` + `value_date`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`isin`|`string`|0|Международный идентификатор выпуска|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`value`|`decimal128(7, 3)`|0|Цена с НКД либо плановая выплата, ₽ на бумагу|
|`unit`|`string`|0|Единица основного показателя value|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`snapshot_only`|`bool`|0|Данные зафиксированы снимком без полной истории версий|
|`maturity`|`date32[day]`|0|Дата погашения или окончания договора|
|`face_value_rub`|`decimal128(6, 2)`|0|Номинал одной бумаги, ₽|
|`coupon_rate`|`decimal128(3, 3)`|0|Ставка купона, доля годовых|
|`coupon_number`|`int64`|2282|Порядковый номер купона|
|`coupon_rub`|`decimal128(4, 2)`|2282|Купон на бумагу, ₽|
|`principal_rub`|`decimal128(6, 2)`|2282|Погашение основного долга на бумагу, ₽|
|`clean_pct`|`decimal128(6, 3)`|70|Чистая цена в процентах номинала|
|`accrued_rub`|`decimal128(4, 2)`|70|Использованный НКД на бумагу, ₽|
|`dirty_rub`|`decimal128(7, 3)`|70|Полная цена одной бумаги с НКД, ₽|
|`board`|`string`|70|Режим торгов|
|`settlement_date`|`date32[day]`|2350|Дата расчётов по поставке|
|`price_source`|`string`|70|Происхождение цены|
|`accrual_method`|`string`|70|Способ определения НКД|
|`vendor_fetched_ts`|`timestamp[us, tz=Europe/Moscow]`|72|Время получения данных поставщиком|
|`vendor_url`|`string`|72|Ссылка на страницу котировок|
|`vendor_volume`|`int64`|72|Объём по данным поставщика в его единицах|
|`vendor_vintage`|`string`|72|Версия выгрузки поставщика|
|`accrued_model_rub`|`decimal128(4, 2)`|72|Расчётный НКД на бумагу, ₽|
|`coupon_start`|`date32[day]`|72|Начало купонного периода|
|`next_coupon`|`date32[day]`|72|Дата ближайшего купона|
|`snapshot_ts`|`timestamp[us, tz=Europe/Moscow]`|2350|Момент биржевого снимка|
|`finmarket_diff_pp`|`decimal128(3, 3)`|2346|Закрытие минус LAST Finmarket в процентных пунктах|
|`quantity_units`|`int64`|**2352**|Количество бумаг в портфеле, штук|
|`haircut`|`double`|**2352**|Фактический дисконт, доля|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**2352**|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**2352**|Время публикации при наличии подтверждения|

## collateral_stress

18 строк · 33 полей · [Сборка](../../scripts/build_collateral_stress.py)

Ключ `instrument_id` + `value_date` + `funding_rub` + `clean_shock` + `haircut_assumption`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`isin`|`string`|0|Международный идентификатор выпуска|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`value`|`decimal128(10, 2)`|0|Дефицит после шока, ₽|
|`unit`|`string`|0|Единица основного показателя value|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`snapshot_only`|`bool`|0|Данные зафиксированы снимком без полной истории версий|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`base_sha256`|`string`|0|SHA-256 базовой таблицы обеспечения|
|`price_source`|`string`|0|Происхождение цены|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`clean_shock`|`decimal128(2, 2)`|0|Относительное изменение чистой цены, доля|
|`haircut_assumption`|`decimal128(1, 1)`|0|Сценарный дисконт, доля|
|`base_clean_pct`|`decimal128(5, 3)`|0|Исходная чистая цена в процентах номинала|
|`base_accrued_rub`|`decimal128(3, 2)`|0|Исходный НКД на бумагу, ₽|
|`base_dirty_rub`|`decimal128(5, 2)`|0|Исходная полная цена на бумагу, ₽|
|`stress_dirty_rub`|`decimal128(5, 2)`|0|Полная цена после шока, округлённая, ₽|
|`capacity_per_bond_rub`|`decimal128(5, 2)`|0|Округлённое финансирование на бумагу, ₽|
|`funding_rub`|`decimal128(12, 2)`|0|Требуемое финансирование, ₽|
|`min_stress_market_value_rub`|`decimal128(12, 2)`|0|Минимальная стоимость обеспечения после шока до округления количества, ₽|
|`required_qty`|`int64`|0|Требуемое целое число бумаг после шока|
|`required_base_market_value_rub`|`decimal128(12, 2)`|0|Стоимость требуемого количества до шока, ₽|
|`unshocked_min_qty`|`int64`|0|Минимум бумаг без шока при том же дисконте|
|`stress_shortfall_rub`|`decimal128(10, 2)`|0|Дефицит финансирования при исходном количестве, ₽|
|`stress_dirty_exact_rub`|`decimal128(10, 7)`|0|Полная цена после шока без округления, ₽|
|`capacity_exact_rub`|`decimal128(11, 8)`|0|Финансирование на бумагу без округления, ₽|
|`additional_qty`|`int64`|0|Число дополнительных бумаг|
|`headroom_after_topup_rub`|`decimal128(5, 2)`|0|Запас после пополнения обеспечения, ₽|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**18**|Время публикации при наличии подтверждения|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**18**|Время события по правилам сборки|

## gov_zero

72 936 строк · 24 полей · [Сборка](../../scripts/build_gov_zero.py)

Ключ `date` + `tenor_years`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`date`|`date32[day]`|0|Дата кривой|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`tenor_years`|`double`|0|Срок узла в котируемых годах|
|`yield`|`double`|0|Опубликованная доходность, доля годовых|
|`yield_cc`|`double`|8700|Непрерывная доходность, доля годовых|
|`discount_factor`|`double`|8700|Стоимость единицы будущей выплаты|
|`value`|`double`|0|Опубликованная доходность в долях годовых|
|`quarter_last`|`bool`|0|Последнее наблюдение квартала в архиве|
|`quarter_closed`|`bool`|0|Квартал завершён|
|`quarter`|`string`|0|Метка квартала|
|`compounding`|`string`|8700|Конвенция начисления доходности|
|`day_count`|`string`|0|База времени|
|`support`|`string`|0|Происхождение узла кривой|
|`currency`|`string`|0|Валюта|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`unit`|`string`|0|Единица основного показателя value|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**72936**|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**72936**|Время публикации при наличии подтверждения|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|

## liquidity

2 259 строк · 29 полей · [Сборка](../../scripts/build_liquidity.py)

Ключ `value_date`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`credited_date`|`date32[day]`|**2259**|День зачёта остатка в усреднение|
|`deficit_rub`|`int64`|0|Дефицит ликвидности с учётом корсчетов и УОР, ₽|
|`deficit_ex_accounts_rub`|`int64`|0|Дефицит без поправки на корсчета и УОР, ₽|
|`standard_claims_rub`|`int64`|0|Требования ЦБ по стандартным операциям, ₽|
|`repo_fx_auctions_rub`|`int64`|0|Аукционные операции РЕПО и валютного свопа, ₽|
|`secured_loan_auctions_rub`|`int64`|0|Аукционные обеспеченные кредиты, ₽|
|`repo_fx_standing_rub`|`int64`|0|РЕПО и валютный своп постоянного действия, ₽|
|`secured_loan_standing_rub`|`int64`|0|Обеспеченные кредиты постоянного действия, ₽|
|`standard_liabilities_rub`|`int64`|0|Обязательства ЦБ по стандартным операциям, ₽|
|`deposit_auctions_rub`|`int64`|0|Депозитные аукционы, ₽|
|`standing_deposits_rub`|`int64`|0|Депозиты постоянного действия, ₽|
|`cbr_bonds_rub`|`int64`|0|Облигации Банка России, ₽|
|`nonstandard_net_rub`|`int64`|0|Сальдо нестандартных операций, ₽|
|`current_accounts_rub`|`int64`|0|Остаток на корсчетах на начало дня, ₽|
|`required_avg_rub`|`int64`|0|Усредняемая величина обязательных резервов, УОР, ₽|
|`uor_preliminary`|`bool`|**2259**|Признак предварительной УОР|
|`known_drain_rub`|`int64`|**2259**|Известный заранее отток, положительный при изъятии, ₽|
|`value`|`int64`|0|Дефицит с поправкой на корсчета и УОР, ₽|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**2259**|Время публикации при наличии подтверждения|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`unit`|`string`|0|Единица основного показателя value|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`source`|`string`|0|Первичный источник либо ссылка на архив|

## liquidity_factors

1 479 строк · 21 полей · [Сборка](../../scripts/build_liquidity_factors.py)

Ключ `value_date`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`cash_flow_rub`|`int64`|0|Вклад изменения наличных денег, ₽|
|`government_and_other_flow_rub`|`int64`|0|Счета правительства и прочие операции, включая подстатьи, ₽|
|`domestic_debt_flow_rub`|`int64`|0|Внутренний госдолг, подстатья, ₽|
|`treasury_deposits_flow_rub`|`int64`|0|Депозиты Казначейства, подстатья, ₽|
|`treasury_repo_flow_rub`|`int64`|0|РЕПО Казначейства, подстатья, ₽|
|`minfin_fx_flow_rub`|`int64`|0|Валютные операции Минфина, подстатья, ₽|
|`cbr_fx_flow_rub`|`int64`|0|Валютные операции Банка России, ₽|
|`cbr_liquidity_flow_rub`|`int64`|0|Операции ЦБ по предоставлению и абсорбированию ликвидности, ₽|
|`net_flow_rub`|`int64`|0|Суммарный фактический поток, плюс означает приток, ₽|
|`value`|`int64`|0|Суммарный фактический поток, ₽|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**1479**|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**1479**|Время публикации при наличии подтверждения|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`unit`|`string`|0|Единица основного показателя value|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`source`|`string`|0|Первичный источник либо ссылка на архив|

## overnight

1 967 строк · 30 полей · [Сборка](../../scripts/build_overnight.py)

Ключ `trade_date`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`trade_date`|`date32[day]`|0|Дата операций денежного рынка|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`key_rate`|`double`|0|Действующая ключевая ставка, доля годовых|
|`corridor_low`|`double`|0|Нижняя граница процентного коридора, доля годовых|
|`corridor_high`|`double`|0|Верхняя граница процентного коридора, доля годовых|
|`miacr`|`double`|9|Ставка МИАКР, доля годовых|
|`ruonia`|`double`|16|Фиксинг RUONIA, доля годовых|
|`min_rate`|`double`|512|Минимальная ставка сделок, доля годовых|
|`q25`|`double`|512|Нижний квартиль ставок, доля годовых|
|`q75`|`double`|512|Верхний квартиль ставок, доля годовых|
|`max_rate`|`double`|512|Максимальная ставка сделок, доля годовых|
|`rusfar_on`|`double`|105|Индекс RUSFAR овернайт, доля годовых|
|`rusfar_1m`|`double`|114|Индекс RUSFAR на месяц, доля годовых|
|`value`|`double`|16|RUONIA, доля годовых|
|`volume_rub`|`int64`|33|Объём сделок RUONIA, ₽|
|`n_trades`|`int32`|512|Число сделок|
|`n_banks`|`int32`|512|Число банков|
|`status_xml`|`int8`|495|Код статуса из исходного XML|
|`outside_corridor`|`bool`|16|RUONIA вне коридора|
|`ruonia_update_ts`|`timestamp[us, tz=Europe/Moscow]`|16|Метка обновления RUONIA по источнику|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**1967**|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**1967**|Время публикации при наличии подтверждения|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`unit`|`string`|0|Единица основного показателя value|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|

## policy

68 строк · 27 полей · [Сборка](../../scripts/build_policy.py)

Ключ `event_id`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`event_id`|`string`|0|Идентификатор заседания|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`action`|`string`|1|Направление решения|
|`unit`|`string`|0|Единица основного показателя value|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`decision_source`|`string`|5|Источник решения|
|`schedule_source`|`string`|0|Источник календаря|
|`time_basis`|`string`|0|Основание для определения доступности|
|`effective_status`|`string`|0|Статус проверки даты действия|
|`scheduled`|`bool`|0|Плановое заседание|
|`meeting_date`|`date32[day]`|0|День заседания|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`effective_date`|`date32[day]`|5|День вступления решения в силу|
|`corridor_date`|`date32[day]`|1|Дата границ коридора в строке решения|
|`release_ts`|`timestamp[us, tz=Europe/Moscow]`|5|Оценка времени объявления по имени файла|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|5|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**68**|Время публикации при наличии подтверждения|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|1|Момент допуска строки в исторический срез|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`value`|`double`|1|Объявленная КС, доля годовых|
|`announced_rate`|`double`|1|Объявленная ключевая ставка, доля годовых|
|`change_bp`|`double`|1|Изменение объявленной ставки в базисных пунктах|
|`corridor_low`|`double`|1|Нижняя граница процентного коридора, доля годовых|
|`corridor_high`|`double`|1|Верхняя граница процентного коридора, доля годовых|

## products

5 497 строк · 35 полей · [Сборка](../../scripts/build_products.py)

Ключ `month` + `series_id`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`client_type`|`string`|0|Тип клиента|
|`instrument`|`string`|0|Тип продукта|
|`segment`|`string`|0|Сегмент новых операций|
|`maturity_label`|`string`|0|Исходная подпись срока|
|`maturity_bucket`|`string`|0|Код срочной корзины|
|`maturity_from`|`string`|261|Нижняя граница срока в формате ISO 8601|
|`maturity_to`|`string`|1493|Верхняя граница срока в формате ISO 8601|
|`bucket_type`|`string`|0|Тип корзины и наличие пересечений|
|`rate_type`|`string`|**5497**|Тип ставки или источник ориентира РЕПО|
|`currency`|`string`|0|Валюта|
|`unit`|`string`|0|Единица основного показателя value|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`source_sheet`|`string`|0|Лист исходной книги|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`parent_segment`|`string`|5390|Вышестоящий сегмент|
|`month`|`date32[day]`|0|Первый день месяца операций|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`report_date`|`date32[day]`|5390|Отчётная дата источника|
|`rate`|`double`|17|Ставка новых операций, доля годовых|
|`value`|`double`|17|Ставка новых операций, доля годовых|
|`turnover_share`|`double`|124|Доля месячного оборота в сегменте|
|`avg_term_months`|`double`|5390|Средний срок в месяцах|
|`amount_rub`|`int64`|5390|Объём новых выдач, ₽|
|`loan_count`|`int64`|5390|Число выдач|
|`source_row`|`int64`|0|Строка исходной книги|
|`subsidized`|`bool`|**5497**|Признак субсидирования|
|`in_partition`|`bool`|0|Входит в непересекающееся разбиение|
|`in_last_60m`|`bool`|0|Ноябрь 2021 — октябрь 2026 включительно|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**5497**|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**5497**|Время публикации при наличии подтверждения|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|

## repo_backtest

15 строк · 28 полей · [Сборка](../../scripts/build_repo_backtest.py)

Ключ `strategy` + `leg_no`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`strategy`|`string`|0|Стратегия фондирования|
|`leg_no`|`int64`|0|Порядковый номер интервала стратегии|
|`leg_start`|`date32[day]`|0|Начало начисления включительно|
|`leg_end`|`date32[day]`|0|Конец начисления исключительно|
|`calendar_days`|`int64`|0|Длина интервала в календарных днях|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`rate_used`|`decimal128(18, 18)`|0|Применённая ставка фондирования, доля годовых|
|`rate_type`|`string`|0|Тип ставки или источник ориентира РЕПО|
|`day_count`|`string`|0|База времени|
|`borrowed_rub`|`int64`|0|Сумма привлечения по стратегии, ₽|
|`interest_rub`|`decimal128(18, 10)`|0|Проценты за интервал до округления до копеек, ₽|
|`value`|`decimal128(10, 2)`|0|Проценты за интервал, ₽ с округлением до копеек|
|`unit`|`string`|0|Единица основного показателя value|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`reference_url`|`string`|0|Ссылка на подтверждающий материал|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`snapshot_only`|`bool`|0|Данные зафиксированы снимком без полной истории версий|
|`holiday_trade_count`|`int64`|14|Число сделок в праздничной выборке|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**15**|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**15**|Время публикации при наличии подтверждения|
|`fee_rub`|`double`|**15**|Комиссия, ₽|
|`bank_spread`|`double`|**15**|Индивидуальная надбавка банка|
|`fixed_quote`|`double`|**15**|Исполнимая фиксированная котировка|

## reserve_periods

96 строк · 35 полей · [Сборка](../../scripts/build_reserve_periods.py)

Ключ `pu_id`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`pu_id`|`string`|0|Код периода усреднения|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`schedule_note`|`string`|89|Примечание к расписанию|
|`spread_method`|`string`|0|Способ взвешивания спреда|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`unit`|`string`|0|Единица основного показателя value|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`schedule_source`|`string`|0|Источник календаря|
|`start_date`|`date32[day]`|0|Дата начала|
|`end_inclusive`|`date32[day]`|0|Последний день периода включительно|
|`end_exclusive`|`date32[day]`|0|Первая дата за границей периода|
|`reporting_month`|`date32[day]`|0|Отчётный месяц|
|`regulation_start`|`date32[day]`|0|Начало регулирования резервов|
|`regulation_end`|`date32[day]`|0|Конец регулирования резервов|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`days`|`int16`|0|Число календарных дней|
|`avg_current_accounts_rub`|`int64`|1|Средний остаток на корсчетах, ₽|
|`avg_special_reserves_rub`|`int64`|1|Средний остаток резервов на специальных счетах, ₽|
|`avg_deficit_rub`|`int64`|1|Средний дефицит ликвидности, ₽|
|`avg_market_liquidity_need_rub`|`int64`|1|Средняя рыночная потребность в ликвидности, ₽|
|`avg_auction_absorption_rub`|`int64`|1|Средняя абсорбция на аукционах, ₽|
|`avg_auction_provision_rub`|`int64`|1|Среднее предоставление на аукционах, ₽|
|`avg_standing_net_rub`|`int64`|1|Среднее сальдо операций постоянного действия, ₽|
|`avg_special_net_rub`|`int64`|1|Среднее сальдо специальных операций, ₽|
|`key_change_bp`|`int64`|1|Изменение КС за период в базисных пунктах|
|`ruonia_spread_bp`|`int64`|1|Официальный средний спред RUONIA к КС в базисных пунктах|
|`avg_ruonia_outstanding_rub`|`int64`|1|Средняя задолженность по операциям RUONIA, ₽|
|`value`|`int64`|1|Средний спред RUONIA к КС, б.п.|
|`schedule_known_ts`|`timestamp[us, tz=Europe/Moscow]`|**96**|Время, когда стал известен график ПУ|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**96**|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**96**|Время публикации при наличии подтверждения|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|1|Момент допуска строки в исторический срез|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|

## swaps

68 981 строк · 33 полей · [Сборка](../../scripts/build_swaps.py)

Ключ `provider_id` + `value_date`

| Поле | Тип Arrow | Пусто | Смысл и шкала |
|---|---|---:|---|
|`family`|`string`|0|Семейство индикаторов|
|`tenor`|`string`|0|Код срока договора|
|`fixing_index`|`string`|0|Базовый индекс плавающей ноги|
|`index`|`string`|0|Обозначение индекса|
|`currency`|`string`|0|Валюта|
|`provider_id`|`string`|0|Код серии Cbonds, строка|
|`instrument_id`|`string`|0|Код инструмента или объекта измерения|
|`series_id`|`string`|0|Код ряда внутри таблицы|
|`quote_type`|`string`|0|Тип значения, mid, фиксинг или внешнее значение|
|`source`|`string`|0|Первичный источник либо ссылка на архив|
|`source_file`|`string`|0|Путь к файлу выгрузки|
|`unit`|`string`|0|Единица основного показателя value|
|`vintage`|`string`|0|Версия источника, дата или контрольная сумма|
|`status`|`string`|0|Режим наблюдения или раскрытия|
|`contributor`|`string`|**68981**|Поставщик котировки|
|`collateral`|`string`|**68981**|Условия обеспечения|
|`conventions_id`|`string`|**68981**|Версия договорных конвенций|
|`value_date`|`date32[day]`|0|Дата привязки строки для фильтра загрузчика|
|`start_date`|`date32[day]`|**68981**|Дата начала|
|`end_date`|`date32[day]`|**68981**|Дата окончания договора|
|`start`|`date32[day]`|**68981**|Дата начала договора|
|`maturity`|`date32[day]`|**68981**|Дата погашения или окончания договора|
|`quote_ts`|`timestamp[us, tz=Europe/Moscow]`|**68981**|Время рыночного среза|
|`event_ts`|`timestamp[us, tz=Europe/Moscow]`|**68981**|Время события по правилам сборки|
|`published_ts`|`timestamp[us, tz=Europe/Moscow]`|**68981**|Время публикации при наличии подтверждения|
|`available_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Момент допуска строки в исторический срез|
|`ingested_ts`|`timestamp[us, tz=Europe/Moscow]`|0|Время локального получения или метка файла|
|`value`|`double`|0|Значение по quote_type, доля годовых|
|`mid`|`double`|26957|Середина котировки из источника, доля годовых|
|`bid`|`double`|**68981**|Сторона покупки, доля годовых|
|`ask`|`double`|**68981**|Сторона продажи, доля годовых|
|`meeting_date_flag`|`bool`|0|Дата совпала с заседанием|
|`unchanged_run`|`int32`|0|Число подряд совпавших наблюдений с текущим|
