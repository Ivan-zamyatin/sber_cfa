from datetime import date

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from scripts.check_government import BASE, LIMIT, daily_groups, evaluate, paired, read


def test_quarter_lock_and_shifted_dates():
    with pytest.raises(ValueError, match="holdout"):
        daily_groups(pa.table({"date": [LIMIT]}))
    groups = daily_groups(pq.read_table(BASE / "nodes.parquet"))
    a = evaluate(groups, 0, 0)
    b = evaluate(groups, 4, 1)
    assert len(a) == len(b) == 27
    assert a[0]["n"] == 41 and b[0]["n"] == 40
    assert all(
        r["next_target"] == s["next_target"] and r["as_of"] > s["as_of"]
        for r, s in zip(a, b)
    )
    assert a[-1]["as_of"] == date(2022, 6, 30) and a[-1]["next_target"] is None
    archived = read(BASE / "predictions.csv")
    for r in a[:-1]:
        subset = [
            abs(float(i["error_bp"]))
            for i in archived
            if i["model"] == "acm2"
            and i["origin"] == str(r["as_of"])
            and i["task"] == "next_curve"
        ]
        assert len(subset) == 9
        assert r["acm2_mae_bp"] == pytest.approx(np.mean(subset), abs=1e-8)


def test_paired_audit_uses_origins_and_checks_alignment():
    source = read(BASE / "predictions.csv")
    rows = list(paired(source))
    assert len(rows) == 9
    assert {r["n"] for r in rows} == {20, 24, 27}
    scores = read(BASE / "scores.csv")
    for row in rows:
        term = "all" if row["years"] is None else str(row["years"])
        values = {
            r["model"]: float(r["mae_bp"])
            for r in scores
            if r["window"] == "all" and r["task"] == row["task"] and r["years"] == term
        }
        assert row["delta_bp"] == pytest.approx(values[row["model"]] - values["carry"])
    with pytest.raises(ValueError, match="Unpaired"):
        list(paired(source[1:]))
    with pytest.raises(ValueError, match="Holdout"):
        list(paired([dict(source[0], target=str(LIMIT)), *source[1:]]))


def test_nonoverlap_phases_partition_errors():
    phases = []
    summary = list(paired(read(BASE / "predictions.csv"), phases=phases))
    for row in summary:
        if row["task"] != "short_average":
            continue
        selected = [
            r
            for r in phases
            if (r["years"], r["model"]) == (row["years"], row["model"])
        ]
        assert len(selected) == row["block"]
        assert sum(r["n"] for r in selected) == row["n"]
        assert sum(r["wins"] for r in selected) == row["wins"]
        assert sum(r["delta_bp"] * r["n"] for r in selected) / row[
            "n"
        ] == pytest.approx(row["delta_bp"])
