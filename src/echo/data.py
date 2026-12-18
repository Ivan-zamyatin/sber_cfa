"""Read the pinned ECHO research snapshot."""

import csv
import hashlib
from calendar import monthrange
from datetime import datetime, time, timedelta
from functools import cached_property
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .config import load_config
from .readers import read_source


class DataStore:
    """Load complete archived tables. Historical cutoffs require publication rules."""

    version = "1.0-rc1"

    def __init__(self, data_dir: str | Path = "data"):
        self.root = Path(data_dir)
        manifest = self.root / "metadata/echo_v1_rc1.csv"
        with manifest.open(encoding="utf-8") as file:
            self._entries = {}
            for row in csv.DictReader(file):
                name = Path(row["file"]).stem
                if row["file"] != f"data/clean/{name}.parquet" or name in self._entries:
                    raise ValueError(f"Invalid manifest entry {row['file']}")
                self._entries[name] = row
        if not self._entries:
            raise ValueError("Empty dataset manifest")

    @property
    def tables(self) -> tuple[str, ...]:
        return tuple(self._entries)

    read_source = staticmethod(read_source)

    @cached_property
    def config(self):
        result = load_config(self.root.parent / "config")
        if result["version"] != self.version or set(result["keys"]) != set(self.tables):
            raise ValueError("Inconsistent release configuration")
        return result

    def load(self, name: str, *, columns=None, start=None, end=None) -> pa.Table:
        entry = self._entries[name]
        content = (self.root / "clean" / f"{name}.parquet").read_bytes()
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise ValueError(f"{name} checksum differs from {self.version}")
        table = pq.read_table(pa.BufferReader(content))
        if table.shape != (int(entry["rows"]), int(entry["columns"])):
            raise ValueError(f"Unexpected dimensions for {name}")
        return subset(table, columns, start, end)

    def asof(self, cutoff):
        return Snapshot(self, cutoff)

    def retrospective(self, cutoff, *, lags):
        """Apply explicit hypothetical calendar-day delays to snapshot-only data."""
        return Snapshot(self, cutoff, lags=lags)

    def validate(self, snapshot=None):
        from .validation import validate

        return validate(self if snapshot is None else snapshot)


MSK = ZoneInfo("Europe/Moscow")


def latest_available(table, cutoff, keys):
    """Select the most recently available revision within each business key."""
    if cutoff.tzinfo is None:
        raise ValueError("cutoff requires timezone")
    filtered = table.filter(pc.less_equal(table["available_ts"], cutoff))
    if not len(filtered):
        return filtered
    order = [
        k for k in ("available_ts", "ingested_ts", "vintage") if k in table.column_names
    ]
    ordered = filtered.sort_by([(k, "ascending") for k in order])
    indices = {}
    for i, key in enumerate(zip(*(ordered[k].to_pylist() for k in keys))):
        indices[key] = i
    return ordered.take(sorted(indices.values()))


class Snapshot:
    def __init__(self, store, cutoff, *, lags=None):
        if not isinstance(cutoff, datetime) or cutoff.tzinfo is None:
            raise ValueError("Use a timezone-aware cutoff")
        self.lags = dict(lags or {})
        allowed = {
            "overnight",
            "swaps",
            "gov_zero",
            "liquidity",
            "liquidity_factors",
            "products",
            "reserve_periods",
            "bank_panel",
        }
        if self.lags.keys() - allowed or any(
            type(v) is not int or v < 1 for v in self.lags.values()
        ):
            raise ValueError(
                "Expected positive calendar-day delays for snapshot series"
            )
        self.store = store
        self.cutoff = cutoff.astimezone(MSK)
        self.tables = store.tables
        self.config = store.config
        self.version = store.version

    def load(self, name, *, columns=None, start=None, end=None):
        table = self.store.load(name)
        if name == "bank_groups":
            table = table.filter(
                pc.less_equal(table["month_start"], self.cutoff.date())
            )
        if name in {"bank_groups", "bank_assets"}:
            # Matching against the final panel is an ex-post diagnostic.
            col = table.schema.get_field_index("matches_bank_panel")
            table = table.set_column(
                col, "matches_bank_panel", pa.nulls(len(table), pa.bool_())
            )
        if name in self.lags:
            anchor = {
                "products": "report_date",
                "reserve_periods": "end_inclusive",
            }.get(name, "value_date")
            delay = timedelta(days=self.lags[name])
            dates = table[anchor].to_pylist()
            if name == "products":
                dates = [
                    max(
                        month.replace(day=monthrange(month.year, month.month)[1]),
                        report or month,
                    )
                    for month, report in zip(table["month"].to_pylist(), dates)
                ]
            estimate = [
                datetime.combine(d + delay, time.min, MSK) if d else None for d in dates
            ]
            if name == "overnight":
                estimate = [
                    max(t, u) if u else t
                    for t, u in zip(estimate, table["ruonia_update_ts"].to_pylist())
                ]
            if name == "reserve_periods":
                estimate = [
                    t if status == "closed" else None
                    for t, status in zip(estimate, table["status"].to_pylist())
                ]
            table = table.append_column("original_available_ts", table["available_ts"])
            table = table.set_column(
                table.schema.get_field_index("available_ts"),
                "available_ts",
                pa.array(estimate, type=pa.timestamp("us", tz=MSK.key)),
            )
        selected = latest_available(table, self.cutoff, self.config["keys"][name])
        result = subset(selected, columns, start, end)
        return result.replace_schema_metadata(
            {
                **(result.schema.metadata or {}),
                "mode": "retrospective" if self.lags else "strict",
                "cutoff": self.cutoff.isoformat(),
                "assumed_lag_days": str(self.lags.get(name, "")),
            }
        )

    def ruonia(self):
        table = self.store.load(
            "overnight", columns=["trade_date", "ruonia", "ruonia_update_ts"]
        )
        return table.filter(pc.less_equal(table["ruonia_update_ts"], self.cutoff))

    def schedule(self, name):
        if name == "reserve_periods":
            fields = [
                "pu_id",
                "start_date",
                "end_exclusive",
                "schedule_known_ts",
                "ingested_ts",
            ]
        elif name == "policy":
            fields = ["event_id", "meeting_date", "scheduled", "ingested_ts"]
        else:
            raise KeyError(name)
        table = self.store.load(name, columns=fields)
        known = table["ingested_ts"]
        if name == "reserve_periods":
            known = pc.coalesce(table["schedule_known_ts"], known)
        if name == "reserve_periods" and "reserve_periods" in self.lags:
            # A closed period's boundaries are known at least by its assumed release.
            closed = self.load(name, columns=["pu_id", "available_ts"]).to_pylist()
            earlier = {r["pu_id"]: r["available_ts"] for r in closed}
            known = pa.array(
                [
                    min(t, earlier.get(pid, t))
                    for t, pid in zip(known.to_pylist(), table["pu_id"].to_pylist())
                ],
                type=known.type,
            )
        return table.filter(pc.less_equal(known, self.cutoff))


def subset(table, columns, start, end):
    if start is not None or end is not None:
        key = "month_start" if "month_start" in table.column_names else "value_date"
        if start is not None and end is not None and start > end:
            raise ValueError("Inverted date range")
        if start is not None:
            table = table.filter(pc.greater_equal(table[key], start))
        if end is not None:
            table = table.filter(pc.less(table[key], end))
    return table if columns is None else table.select(columns)
