from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from openpyxl import Workbook

from echo import DataStore, MarketCalendar, split_periods
from echo.data import latest_available

ROOT = Path(__file__).resolve().parents[1]
store = DataStore(ROOT / "data")
cutoff = datetime(2024, 12, 13, 13, tzinfo=ZoneInfo("Europe/Moscow"))


def test_catalog_and_report():
    assert len(store.config["instruments"]) == 57
    assert len(store.validate()) == 14
    assert len(store.validate(store.asof(cutoff))) == 14


def test_revision():
    t = pa.table(
        {
            "id": [1, 1, 1],
            "available_ts": [
                cutoff - timedelta(days=1),
                cutoff,
                cutoff + timedelta(seconds=1),
            ],
            "v": [1, 2, 3],
        }
    )
    assert latest_available(t, cutoff, ["id"])["v"].to_pylist() == [2]
    with pytest.raises(ValueError):
        store.asof(datetime(2024, 1, 1))


def test_release():
    row = store.load("policy").to_pylist()[0]
    instant = row["release_ts"]
    assert not len(store.asof(instant - timedelta(seconds=1)).load("policy"))
    assert len(store.asof(instant).load("policy")) == 1
    assert "announced_rate" not in store.asof(instant).schedule("policy").column_names
    snap = store.asof(cutoff)
    assert len(snap.load("swaps")) == 0
    assert max(snap.ruonia()["ruonia_update_ts"].to_pylist()) <= cutoff


def test_scenario():
    with pytest.raises(ValueError):
        store.retrospective(cutoff, lags={"swaps": 0})
    snap = store.retrospective(
        cutoff, lags={"swaps": 1, "reserve_periods": 2, "products": 60}
    )
    t = snap.load("swaps", columns=["value_date"])
    assert t.schema.metadata[b"mode"] == b"retrospective"
    assert max(t["value_date"].to_pylist()) < cutoff.date()
    assert (
        max(snap.load("reserve_periods")["end_inclusive"].to_pylist()) < cutoff.date()
    )
    assert len(snap.load("products"))


def test_calendar():
    cal = MarketCalendar(store)
    a, b = date(2024, 12, 28), date(2025, 1, 9)
    grid = cal.intervals(a, b, [a, b])
    assert sum(x["days"] for x in grid) == 12
    boundary = store.load("reserve_periods")["start_date"][10].as_py()
    a, b = boundary - timedelta(days=2), boundary + timedelta(days=2)
    left, right = cal.intervals(a, b, [a, b])
    assert (
        left["pu_id"] != right["pu_id"]
        and left["fixing_date"] == right["fixing_date"] == a
    )
    assert cal.decision(date(2024, 12, 20))[0] == cutoff
    assert (
        sum(x["days"] for x in cal.intervals(date(2024, 12, 13), date(2025, 1, 13)))
        == 31
    )


def test_readers(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text('Ставка\n0,25\n0\n""\n')
    settings = dict(mapping={"Ставка": "rate"}, numeric=["rate"])
    assert store.read_source(path, delimiter=";", **settings)["rate"].to_pylist() == [
        0.25,
        0,
        None,
    ]
    wb = Workbook()
    wb.active.append(["Ставка"])
    wb.active.append([0.25])
    wb.save(tmp_path / "a.xlsx")
    pq.write_table(pa.table({"Ставка": [0.25]}), tmp_path / "a.parquet")
    for ext in ["xlsx", "parquet"]:
        assert (
            store.read_source(tmp_path / f"a.{ext}", **settings)["rate"][0].as_py()
            == 0.25
        )


def test_holdout():
    assert split_periods(list(range(10)) + [9]) == (list(range(8)), [8, 9])


def test_metadata_safety():
    snap = store.asof(cutoff)
    groups = snap.load("bank_groups")
    assert groups["matches_bank_panel"].null_count == len(groups)
    assert max(groups["month_start"].to_pylist()) <= cutoff.date()
    future = store.asof(datetime(2026, 12, 15, tzinfo=cutoff.tzinfo))
    assert date(2026, 12, 18) in future.schedule("policy")["meeting_date"].to_pylist()
    assert date(2026, 12, 18) not in future.load("policy")["meeting_date"].to_pylist()


def test_full_retrospective():
    snap = store.retrospective(
        cutoff, lags={"products": 60, "reserve_periods": 2, "liquidity": 1}
    )
    assert len(snap.load("products")) > 1000
    assert len(snap.schedule("reserve_periods")) == len(snap.load("reserve_periods"))
    assert len(store.validate(snap)) == 14
