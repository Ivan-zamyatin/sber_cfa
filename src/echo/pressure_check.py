"""Alternative pressure signals for diagnostics only."""

import numpy as np
from .pressure import features


def signal(row, kind, opening=None):
    if kind == "opening":
        if opening is None:
            raise ValueError("Missing opening")
        return 1 - opening / row["uor"]
    if kind == "raw":
        return row["gap"]
    if kind == "scaled":
        return (
            row["gap"] * row["remaining"] / (row["completed_days"] + row["remaining"])
        )
    raise ValueError(kind)


def unrestricted(frame, exclude_final=False):
    x, y = [], []
    for i, r in enumerate(frame):
        if exclude_final and r["last"]:
            continue
        if r["first"]:
            lag = 0.0
        elif (
            i
            and frame[i - 1]["end"] == r["start"]
            and frame[i - 1]["pu_id"] == r["pu_id"]
        ):
            lag = frame[i - 1]["z"]
        else:
            continue
        if lag is None or r["z"] is None:
            continue
        x.append([lag, *features(r)])
        y.append(r["z"])
    return np.linalg.lstsq(x, y, rcond=None)[0][0]


class Flat:
    """Infinite sigma limit, retaining alpha and A."""

    def fit(self, frame):
        y = [r["ruonia"] - (r["low"] + r["high"]) / 2 for r in frame]
        X = np.array([[1, r["A"]] for r in frame])
        self.alpha, self.beta = np.linalg.lstsq(X, y, rcond=None)[0]
        self.mse = np.mean((y - X @ [self.alpha, self.beta]) ** 2)
        return self

    def predict(self, z, low, high, A):
        return (low + high) / 2 + self.alpha + self.beta * A
