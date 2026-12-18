"""Full four-chain fits; retain individual posterior draws and convergence gates."""

import json

import numpy as np
from run_products import OUT, SEED, prepare, write

from echo.ecm import ProductECM

CASES = {
    "base": {},
    "wide": {"prior_scale": 2},
    "low_beta": {"beta_center": 0.5},
    "overshoot": {"overshoot": True},
}


def run(sample, case):
    model = ProductECM(**CASES[case], seed=SEED).fit(
        sample, target_accept=0.995 if case in ("base", "overshoot") else 0.95
    )
    print(case, model.names, model.diagnostics, flush=True)
    stats = dict(case=case, **model.diagnostics)
    np.savez_compressed(
        OUT / (case + ".npz"), series=model.names, means=model.means, **model.draws
    )
    (OUT / (case + ".json")).write_text(json.dumps(stats, indent=2) + "\n")
    return stats


if __name__ == "__main__":
    sample = prepare()
    for case in CASES:
        run(sample, case)
    write(
        "chains", [json.loads((OUT / (case + ".json")).read_text()) for case in CASES]
    )
