"""Write a synthetic payroll table to data/employees.csv (deterministic).

Every value is generated. No real people, no real figures.

    python -m blind.make_data [--rows 100]
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "employees.csv"

DEPARTMENTS = {
    # department: (share of staff, hourly rate range in USD, bonus range in EUR)
    "Engineering": (0.35, (55, 95), (2000, 9000)),
    "Sales": (0.25, (35, 70), (3000, 15000)),
    "Support": (0.25, (25, 45), (500, 3000)),
    "Finance": (0.15, (45, 80), (1500, 6000)),
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=100)
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)

    names = list(DEPARTMENTS)
    shares = np.array([DEPARTMENTS[d][0] for d in names])
    depts = rng.choice(names, size=args.rows, p=shares / shares.sum())

    OUT.parent.mkdir(exist_ok=True)
    with OUT.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["employee_id", "department", "hours", "hourly_rate_usd", "bonus_eur"])
        for i, d in enumerate(depts, start=1):
            _, (r_lo, r_hi), (b_lo, b_hi) = DEPARTMENTS[d]
            hours = round(float(rng.uniform(20, 42)), 1)
            rate = round(float(rng.uniform(r_lo, r_hi)), 2)
            bonus = int(rng.integers(b_lo, b_hi) // 50 * 50)
            w.writerow([f"E{i:03d}", d, hours, rate, bonus])
    print(f"wrote {args.rows} synthetic rows to {OUT}")


if __name__ == "__main__":
    main()
