"""Validate release keys, timestamps and cross-table invariants."""

from math import ceil

import pyarrow as pa
import pyarrow.compute as pc


def split_periods(completed, fraction=0.2):
    if not 0 < fraction < 1:
        raise ValueError("Invalid holdout fraction")
    periods = sorted(set(completed))
    boundary = len(periods) - ceil(len(periods) * fraction)
    return periods[:boundary], periods[boundary:]


def validate(data):
    report = []
    for name in data.tables:
        table = data.load(name)
        keys = data.config["keys"][name]
        unique = set(zip(*(table[k].to_pylist() for k in keys)))
        if len(unique) != len(table):
            raise ValueError(f"{name}: duplicate key")
        for field in table.schema:
            if pa.types.is_timestamp(field.type) and field.type.tz != "Europe/Moscow":
                raise ValueError(f"{name}: timezone {field.name}")
        if hasattr(data, "cutoff") and (
            table["available_ts"].null_count
            or pc.any(pc.greater(table["available_ts"], data.cutoff)).as_py()
        ):
            raise ValueError(f"{name}: future information")
        if name == "overnight":
            outside = pc.or_(
                pc.less(table["key_rate"], table["corridor_low"]),
                pc.greater(table["key_rate"], table["corridor_high"]),
            )
            if pc.any(outside).as_py():
                raise ValueError("Policy rate outside corridor")
        if name == "collateral":
            observed = table.filter(pc.is_valid(table["dirty_rub"]))
            for row in observed.to_pylist():
                if (
                    row["dirty_rub"]
                    != row["face_value_rub"] * row["clean_pct"] / 100
                    + row["accrued_rub"]
                ):
                    raise ValueError("Dirty price mismatch")
        if name == "swaps":
            catalog = data.config["instruments"]
            for pid, family, tenor, index in set(
                zip(
                    *(
                        table[k].to_pylist()
                        for k in ["provider_id", "family", "tenor", "fixing_index"]
                    )
                )
            ):
                row = catalog[pid]
                if (family, tenor, index) != (
                    row["family"],
                    row["tenor"],
                    row["fixing_index"],
                ):
                    raise ValueError(f"Incorrect specification {pid}")
        if name == "reserve_periods":
            for r in table.to_pylist():
                if (r["end_exclusive"] - r["start_date"]).days != r["days"]:
                    raise ValueError(r["pu_id"])
        if name == "bank_groups" and any(
            r["publication_date"] >= r["month_start"] for r in table.to_pylist()
        ):
            raise ValueError("Group lookahead")
        dates = table["month_start" if name == "bank_groups" else "value_date"]
        report.append(
            dict(
                table=name,
                rows=len(table),
                first=pc.min(dates).as_py(),
                last=pc.max(dates).as_py(),
                missing_dates=dates.null_count,
                unknown_availability=table["available_ts"].null_count,
            )
        )
    return pa.Table.from_pylist(report)
