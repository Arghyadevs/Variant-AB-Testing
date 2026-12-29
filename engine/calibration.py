"""Offline simulation of the existing fixed-horizon conversion test."""
import argparse
import json
from math import sqrt
from random import Random
from statistics import NormalDist

from .metrics import VariantMetrics
from .statistics import analyze


SCENARIOS = (
    ("balanced_null", 500, 500, 0.10, 0.10),
    ("balanced_lift", 500, 500, 0.10, 0.15),
    ("imbalanced_null", 800, 200, 0.10, 0.10),
    ("low_rate_lift", 800, 200, 0.01, 0.03),
    ("sparse_null", 20, 20, 0.01, 0.01),
)


def _arm(rng, name, users, rate):
    converted = sum(rng.random() < rate for _ in range(users))
    return VariantMetrics(name, users, converted, converted / users, converted)


def _interval(rejected, trials):
    """95% Wilson score interval for a binomial rejection proportion."""
    z = NormalDist().inv_cdf(0.975)
    p = rejected / trials
    center = rejected + z * z / 2
    radius = z * sqrt(trials * p * (1 - p) + z * z / 4)
    denominator = trials + z * z
    return [0.0 if not rejected else (center - radius) / denominator,
            1.0 if rejected == trials else (center + radius) / denominator]


def simulate(trials, seed):
    if not 1 <= trials <= 10_000:
        raise ValueError("trials must be between 1 and 10000")
    rng = Random(seed)
    rows = []
    for scenario, n0, n1, p0, p1 in SCENARIOS:
        rejected = no_decision = 0
        for _ in range(trials):
            decision = analyze(_arm(rng, "A", n0, p0), _arm(rng, "B", n1, p1))["significant"]
            rejected += decision is True
            no_decision += decision is None
        rows.append({
            "scenario": scenario, "control_users": n0, "treatment_users": n1,
            "control_rate": p0, "treatment_rate": p1,
            "rejections": rejected, "no_decision": no_decision,
            "rejection_rate": rejected / trials, "mc_interval_95": _interval(rejected, trials),
        })
    return {"method": "fixed_horizon", "alpha": 0.05, "seed": seed, "trials": trials, "scenarios": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    try:
        summary = simulate(args.trials, args.seed)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
