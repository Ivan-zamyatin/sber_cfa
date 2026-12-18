"""Independent, monthly evidence on funding. Never infer a group from RUONIA."""

from datetime import timedelta
import numpy as np
from scipy.stats import t


def previous_month(d):
    return (d - timedelta(days=1)).replace(day=1)


def ratio(a, b):
    return a / b if b else None


class BankPanel:
    def __init__(self, store):
        self.panel = {}
        self.months = set()
        for r in store.load("bank_panel").to_pylist():
            d = r["value_date"]
            self.months.add(d)
            if (
                r["status"] == "detail"
                and r["bank_id"] != "3279"
                and "НКО " not in r["bank_name"].upper()
            ):
                self.panel.setdefault(d, {})[r["bank_id"]] = r
        self.groups = store.load("bank_groups").to_pylist()

    def annual(self, method="dynamic_806", size=5, review_month=12):
        # Reuse only validated rankings available on review day.
        eligible = {}
        for r in self.groups:
            d = r["month_start"]
            if (
                r["group_method"] == method
                and r["available_ts"].date() <= d
                and r[f"top{size}"]
            ):
                eligible.setdefault(d, set()).add(r["regnum"])
        out = {}
        for d in sorted(self.months):
            review = d.replace(
                year=d.year - int(d.month < review_month), month=review_month
            )
            latest = max(
                (m for m, g in eligible.items() if m == review and len(g) == size),
                default=None,
            )
            out[d] = eligible.get(latest)
        return out

    def compare(self, groups, drains=None, balanced=False, min_clusters=20):
        """Groups keyed by reporting date. Drains keyed by first day of flow month."""
        common = (
            set.intersection(*(set(p) for p in self.panel.values()))
            if self.panel
            else set()
        )
        stats = []
        samples = {}
        for d, p in sorted(self.panel.items()):
            large = groups.get(d)
            if not large:
                continue
            ids = set(p) & common if balanced else set(p)
            for label, members in (("L", ids & large), ("S", ids - large)):
                rows = [p[i] for i in sorted(members)]

                def total(k):
                    return sum(r[k] for r in rows)

                c, b = total("cbr_rub"), total("borrowed_rub")
                stats.append(
                    dict(
                        date=d,
                        group=label,
                        n=len(rows),
                        missing_L=len(large - ids),
                        balanced=balanced,
                        share=ratio(c, c + b),
                        net_to_gross=ratio(
                            total("placed_rub") - b, total("assets_gross_rub")
                        ),
                        hhi=ratio(sum(r["cbr_rub"] ** 2 for r in rows), c * c),
                    )
                )
            prev = previous_month(d)
            if prev in self.panel:
                pairs = {}
                for i in ids & self.panel[prev].keys():
                    a, b = self.panel[prev][i]["cbr_share"], p[i]["cbr_share"]
                    if None not in (a, b):
                        pairs[i] = (b - a, int(i in large))
                samples[prev] = pairs
        report = dict(changes=len(samples), status="missing_drains", statistics=stats)
        months = sorted(samples.keys() & (drains or {}).keys())
        if not months:
            return report
        ids = sorted(set.intersection(*(set(samples[m]) for m in months)))
        report.update(months=len(months), banks=len(ids), status="few_clusters")
        if min(len(ids), len(months)) < min_clusters:
            return report
        y, g = np.array([[samples[m][i] for i in ids] for m in months]).transpose(
            2, 0, 1
        )

        def within(x):
            return x - x.mean(0) - x.mean(1, keepdims=True) + x.mean()

        x = within(g * np.array([drains[m] for m in months])[:, None])
        y = within(y)
        group = within(g)
        if np.any(group):
            for v in (x, y):
                v -= group * (group * v).sum() / (group**2).sum()
        denom = (x * x).sum()
        if np.allclose(x, 0):
            return dict(report, status="unidentified")
        coefficient = (x * y).sum() / denom
        score = x * (y - coefficient * x) / denom
        variance = (
            sum((score.sum(axis) ** 2).sum() for axis in (0, 1)) - (score**2).sum()
        )
        if variance < 0:
            return dict(report, status="invalid_variance", coefficient=coefficient)
        margin = t.ppf(0.975, min(x.shape) - 1) * np.sqrt(variance)
        return dict(
            report,
            status="estimated",
            coefficient=coefficient,
            ci95=[coefficient - margin, coefficient + margin],
        )
