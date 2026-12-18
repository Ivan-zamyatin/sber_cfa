import numpy as np


def features(row):
    return [
        1.0,
        float(row["first"]),
        float(row["last"]),
        float(row["month_end"]),
        float(row["long_interval"]),
    ]


class PressureModel:
    def fit(self, frame, *, ar0=False):
        design = []
        target = []
        previous = None
        for row in frame:
            if row["first"]:
                lag = 0.0
            elif (
                previous
                and previous["end"] == row["start"]
                and previous["pu_id"] == row["pu_id"]
            ):
                lag = previous["z"]
            else:
                lag = None
            previous = row
            if lag is None or row["z"] is None:
                continue
            design.append([lag, *features(row)])
            target.append(row["z"])
        if len(target) < 2:
            raise ValueError("Insufficient contiguous pressure observations")
        matrix = np.array(design)
        y = np.array(target)
        keep = np.ptp(matrix, axis=0) > 0
        keep[1] = True
        beta = np.zeros(matrix.shape[1])
        beta[keep] = np.linalg.lstsq(matrix[:, keep], y, rcond=None)[0]
        self.constrained = abs(beta[0]) >= 1
        W = matrix[:, 1:]

        def refit(rho):
            return np.linalg.lstsq(W, y - rho * matrix[:, 0], rcond=None)[0]

        self.ar0_mse = float(np.mean((y - W @ refit(0)) ** 2))
        if ar0:
            beta[0] = 0
            beta[1:] = refit(0)
        elif self.constrained:
            beta[0] = np.clip(beta[0], -0.999, 0.999)
            beta[1:] = refit(beta[0])
        self.rho, self.beta = beta[0], beta[1:]
        self.sigma = np.mean((y - matrix @ beta) ** 2) ** 0.5
        self.n = len(y)
        return self

    def predict(self, z, row):
        return self.beta @ features(row) + (0 if row["first"] else self.rho * z)
