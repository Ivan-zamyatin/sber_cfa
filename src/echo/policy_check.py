"""One-meeting physical forecasts. Inputs to the fit must be available by cutoff."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import NormalDist
from statistics import median
import numpy as np
from .policy import PolicyModel


def forecasts(events, minimum=20):
    history = sorted(events, key=lambda e: e["available_ts"])
    ar = PolicyModel(minimum).fit(history)
    if ar.n < minimum:
        return None
    x = np.array(
        [
            (a["announced_rate"], a["change_bp"] / 10000, b["announced_rate"])
            for a, b in zip(history, history[1:])
            if b["scheduled"]
        ]
    )
    k, step, y = x.T
    design = np.column_stack([np.ones(len(x)), step])
    beta = np.linalg.lstsq(np.column_stack([design, k]), y, rcond=None)[0]
    rho = np.clip(beta[-1], 0, 0.999)
    c, gamma = np.linalg.lstsq(design, y - rho * k, rcond=None)[0]
    last = history[-1]
    level = last["announced_rate"]
    return dict(
        n_train=ar.n,
        hold=level,
        ar=ar.intercept + ar.rho * level,
        lag_step=c + rho * level + gamma * last["change_bp"] / 10000,
        gamma=gamma,
    )


def available(row, cutoff):
    stamp = row.get("publication_msk")
    if stamp:
        t = datetime.fromisoformat(stamp)
        if t.tzinfo is None:
            return False
    else:
        d = row.get("publication") or row.get("publication_date")
        if not d:
            return False
        t = datetime.fromisoformat(d).replace(tzinfo=cutoff.tzinfo) + timedelta(days=1)
    return t <= cutoff and all(
        not row.get(k) or datetime.fromisoformat(row[k]) <= cutoff
        for k in ("updated_msk", "pdf_created_msk")
    )


def survey(meeting, cutoff, banks, polls):
    points = {}
    for r in banks:
        if r["meeting"] == str(meeting) and available(r, cutoff):
            if r["bank_id"] in points:
                raise ValueError("Duplicate bank")
            points[r["bank_id"]] = float(r["rate_pct"]) / 100
    eligible = [
        r
        for r in polls
        if r["meeting_date"] == str(meeting)
        and r["median_rate_pct"]
        and available(r, cutoff)
    ]
    poll = max(eligible, key=lambda r: r["publication_date"], default=None)
    return dict(
        n_banks=len(points),
        banks="|".join(sorted(points)),
        panel=median(points.values()) if len(points) >= 2 else None,
        poll=float(poll["median_rate_pct"]) / 100 if poll else None,
        poll_id=poll["poll_id"] if poll else None,
        poll_url=poll["source_url"] if poll else None,
    )


@dataclass(frozen=True)
class SurveyHybrid:
    cutoff: datetime
    meeting: date
    mean: float
    sd: float
    source: str
    n_errors: int
    scale_source: str

    @classmethod
    def fit(cls, row, history, min_banks=2, min_errors=8):
        """One scheduled decision only. Scale is historical RMS forecast error."""
        if (
            min_banks < 2
            or min_errors < 1
            or row["cutoff"].tzinfo is None
            or row["meeting"] <= row["cutoff"].date()
        ):
            raise ValueError("Invalid hybrid settings")

        def panel(r):
            return r["n_banks"] >= min_banks

        def predict(r):
            return r["panel"] if panel(r) else r["hold"]

        known = [
            r
            for r in history
            if r["available_ts"]
            and r["available_ts"] <= row["cutoff"]
            and r["meeting"] < row["meeting"]
        ]
        group = [r for r in known if panel(r) == panel(row)]
        sample = group if len(group) >= min_errors else known
        if len(sample) < min_errors:
            return None
        sd = float(np.sqrt(np.mean([(predict(r) - r["actual"]) ** 2 for r in sample])))
        return cls(
            row["cutoff"],
            row["meeting"],
            predict(row),
            sd,
            "panel" if panel(row) else "hold",
            len(sample),
            "conditional" if sample is group else "pooled",
        )

    def interval(self, coverage=0.9):
        margin = NormalDist().inv_cdf((1 + coverage) / 2) * self.sd
        return self.mean - margin, self.mean + margin
