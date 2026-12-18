# ECHO · Трансмиссия ключевой ставки

[![Тесты](https://github.com/Ivan-zamyatin/sber_cfa/actions/workflows/tests.yml/badge.svg)](https://github.com/Ivan-zamyatin/sber_cfa/actions/workflows/tests.yml)
[**Статья**](output/pdf/echo.pdf) · [Презентация](output/pdf/presentation.pdf) · [Ответы на вопросы](output/pdf/defense.pdf) · [Ноутбук](research.ipynb) · [Данные](data/README.md)

Как быстро решение Банка России меняет стоимость денег для банка? ECHO прослеживает передачу ставки от резервов и однодневного фондирования к свопам, кривой ОФЗ, кредитам и вкладам. Практическая задача казначея состоит в выборе между фиксированной ставкой на месяц и ежедневным продлением РЕПО на 1 млрд рублей.

## Реакция на повышение ставки на 100 б.п.

На пятую торговую дату после решения ставки денежного рынка меняются примерно на 70 б.п. Для всех трёх сроков ОФЗ доверительные интервалы включают ноль. Оценки локальных проекций по 52 плановым решениям описывают связь с объявленным шагом ставки. Рынок мог заранее учесть часть решения.

| Ставка | Изменение, б.п. | Нижняя граница 95% ДИ | Верхняя граница 95% ДИ |
|:---|---:|---:|---:|
| RUONIA | 71,2 | 59,9 | 82,6 |
| RUSFAR | 69,5 | 56,7 | 82,2 |
| ОФЗ 1 год | 13,9 | −2,2 | 30,0 |
| ОФЗ 5 лет | 3,4 | −9,3 | 16,2 |
| ОФЗ 10 лет | −1,0 | −10,7 | 8,7 |

![Реакция ставок денежного рынка и доходностей ОФЗ по горизонтам](docs/transmission.png)

[Оценки по горизонтам](outputs/research/case/lp.csv) · [Устойчивость результатов](outputs/research/case/sensitivity.csv) · [Сценарии чистого процентного дохода](outputs/research/case/nii.csv)

## Как воспроизвести результаты

Для проверки арифметики статьи достаточно скачать репозиторий и запустить скрипт стандартным Python. Для повторной оценки моделей установите зависимости. Команды рассчитаны на Python 3.12 и оболочку Bash или Zsh.

```bash
git clone --depth 1 https://github.com/Ivan-zamyatin/sber_cfa.git
cd sber_cfa
python3 report/verify_results.py

python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install setuptools wheel
python -m pip install -r requirements-products.lock
python -m pip install --no-build-isolation -e .
python -m pytest -q
```

Для работы с исследованием выполните `python -m pip install jupyterlab`, затем `jupyter lab research.ipynb` из корня проекта. В ноутбуке уже сохранены результаты. [Инструкция по сборке](report/README.md) описывает подготовку графиков и PDF. Команда `make -C report article` собирает статью с готовыми рисунками через pdfLaTeX и Biber.

## Данные и Python API

Основная версия **1.0-rc1** содержит 14 связанных таблиц Parquet и 190 383 строки. У каждой таблицы своя частота и ключ. Пример выборки однодневной ставки на период декабрьского бэктеста возвращает 14 наблюдений.

```python
from datetime import date
from echo import DataStore

store = DataStore("data")
rates = store.load(
    "overnight",
    start=date(2024, 12, 13),
    end=date(2025, 1, 13),
    columns=["trade_date", "ruonia"],
)
print(rates.to_pandas())
```

| Материалы | Содержание |
|:---|:---|
| [Исходники данных](data/raw/) · [Дополнительные выгрузки](new_data3/) | Архивы, рыночные ряды и первичные файлы |
| [Готовые таблицы](data/clean/) · [Словарь](data/metadata/dictionary.md) · [Контрольные суммы](data/metadata/echo_v1_rc1.csv) | Основной набор для загрузчика |
| [Обновления rc2](data/rc2/) | Отдельные версии overnight и swaps. Загрузчик основной версии их автоматически не подставляет |
| [Библиотека](src/echo/) · [Скрипты](scripts/) · [Тесты](tests/) | Модели, подготовка данных и проверки |
| [Гипотезы](ALM_hypotheses.md) · [Литература](ALM_literature.md) · [Теория](Echo_Thoery_updated.md) · [Реализация](Echo_Python_updated.md) | Методика, допущения и границы интерпретации |
| [Результаты](outputs/research/) · [Исходники статьи](report/) | Оценки, графики, LaTeX и библиография |

Гипотезы уточнялись после просмотра данных. Время публикации известно не для всех наблюдений. Дневные котировки разных семейств свопов следует анализировать раздельно. Расчёты потребности в залоге зависят от сценария дисконта и не подтверждают фактический доступный лимит банка.

## Авторы

[Даниил Дашевский](https://github.com/daniil-dashevskiy) · [Иван Замятин](https://github.com/Ivan-zamyatin)
