"""Independent arithmetic checks of the exported research tables (stdlib only)."""

import csv
from math import isclose, ceil
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / "outputs/research/case"


def read(key):
    with (BASE / (key + ".csv")).open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def verify():
    lp = read("lp")
    assert len(lp) == 25
    for r in lp:
        assert float(r["lo"]) < float(r["beta"]) < float(r["hi"])
    for a in ["RUONIA", "RUSFAR"]:
        spans = [r for r in read("regimes") if r["asset"] == a]
        assert sum(int(r["days"]) for r in spans) == 1844
        assert min(int(r["days"]) for r in spans) >= ceil(0.15 * 1844)
        scores = [r for r in read("bic") if r["asset"] == a]
        assert int(min(scores, key=lambda r: float(r["bic"]))["cuts"]) == len(spans) - 1
        assert len([r for r in read("rolling") if r["asset"] == a]) == 52 - 24 + 1
    assert len(read("h3")) == 24
    for r in read("h3"):
        assert isclose(float(r["diff"]), float(r["EH"]) - float(r["TP"]), abs_tol=1e-8)
    for r in read("mae"):
        assert float(r["direct"]) < float(r["base"]) < float(r["ols"])
    paths = read("retail")
    assert len(paths) == 48 and len(read("nii")) == 4
    for r in read("nii"):

        def path(mode, key):
            values = [
                float(x[key])
                for x in paths
                if x["shock"] == r["shock"] and x["mode"] == mode
            ]
            assert len(values) == 12
            return values

        for col, total in [("loan_bp", "income_mln"), ("deposit_bp", "expense_mln")]:
            new = path("monthly", col)
            for i, v in enumerate(path("cohort", col), 1):
                assert isclose(v, sum(new[:i]) / 12, abs_tol=1e-8)
            assert isclose(
                sum(path(r["mode"], col)) / 120, float(r[total]), abs_tol=1e-8
            )
        assert isclose(
            float(r["income_mln"]) - float(r["expense_mln"]),
            float(r["nii_mln"]),
            abs_tol=1e-8,
        )
    print(
        "Verified LP, BIC, rolling windows, forecast rankings, H3 contrasts and retail NII"
    )


if __name__ == "__main__":
    verify()
