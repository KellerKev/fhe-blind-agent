"""Write a synthetic payroll table to data/employees.csv (deterministic).

Every value is generated. No real people, no real figures.

The company is built to make a pay-transparency demo interesting:

  * fewer women in senior positions (a "composition" gap overall);
  * within Senior, women are paid about 8 % less for the same level
    (the kind of gap the EU Pay Transparency Directive asks employers to
    explain or fix when it reaches 5 %);
  * within the other levels the gap is around 1 %;
  * Finance's leadership team is five men and one woman, so "Finance leads"
    minus "Finance leads who are men" would single her out;
  * three employees have gender X, a group too small to report on.

    python -m blind.make_data
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "employees.csv"

DEPARTMENTS = ["Engineering", "Sales", "Support", "Finance"]
LEVELS = ["Junior", "Mid", "Senior", "Lead"]

# Exact head counts: level -> gender -> (Engineering, Sales, Support, Finance)
HEADCOUNT = {
    "Junior": {"F": (8, 7, 8, 5), "M": (9, 6, 7, 4), "X": (0, 0, 1, 0)},
    "Mid":    {"F": (8, 8, 8, 6), "M": (14, 9, 7, 6), "X": (1, 0, 0, 0)},
    "Senior": {"F": (5, 5, 4, 4), "M": (13, 8, 6, 5), "X": (0, 1, 0, 0)},
    "Lead":   {"F": (2, 2, 2, 1), "M": (7, 5, 3, 5), "X": (0, 0, 0, 0)},
}

BASE_RATE = {"Junior": (22, 28), "Mid": (30, 38), "Senior": (40, 50), "Lead": (55, 68)}  # EUR/hour
DEPT_FACTOR = {"Engineering": 1.10, "Sales": 1.00, "Support": 0.88, "Finance": 1.05}
BONUS_CHANCE = {"Junior": 0.40, "Mid": 0.60, "Senior": 0.80, "Lead": 1.00}
BONUS_RANGE = {"Junior": (500, 1500), "Mid": (1500, 4000), "Senior": (3000, 8000), "Lead": (8000, 20000)}


def gender_factor(level: str, gender: str, rng) -> float:
    """Within-level pay difference built into the synthetic data."""
    if gender != "F":
        return 1.0
    if level == "Senior":
        return float(rng.uniform(0.90, 0.94))   # ~8 % below men at the same level
    return float(rng.uniform(0.98, 1.01))       # ~1 %


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)

    people = []
    for level, by_gender in HEADCOUNT.items():
        for gender, counts in by_gender.items():
            for dept, n in zip(DEPARTMENTS, counts):
                for _ in range(n):
                    lo, hi = BASE_RATE[level]
                    rate = rng.uniform(lo, hi) * DEPT_FACTOR[dept] * gender_factor(level, gender, rng)
                    part_time = rng.random() < (0.20 if gender == "F" else 0.05)
                    hours = rng.uniform(20, 30) if part_time else rng.uniform(36, 40)
                    chance = min(1.0, BONUS_CHANCE[level] * (1.15 if dept == "Sales" else 1.0))
                    got_bonus = rng.random() < chance
                    bonus = 0
                    if got_bonus:
                        b_lo, b_hi = BONUS_RANGE[level]
                        amount = rng.uniform(b_lo, b_hi) * (1.5 if dept == "Sales" else 1.0)
                        if gender == "F" and level in ("Senior", "Lead"):
                            amount *= 0.9
                        bonus = int(amount // 50 * 50)
                    people.append({
                        "department": dept, "job_level": level, "gender": gender,
                        "hours": round(float(hours), 1),
                        "hourly_rate_eur": round(float(rate), 2),
                        "bonus_eur": bonus,
                        "bonus_received": 1 if bonus > 0 else 0,
                    })

    order = rng.permutation(len(people))
    OUT.parent.mkdir(exist_ok=True)
    cols = ["employee_id", "department", "job_level", "gender",
            "hours", "hourly_rate_eur", "bonus_eur", "bonus_received"]
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for i, idx in enumerate(order, start=1):
            w.writerow({"employee_id": f"E{i:03d}", **people[idx]})
    print(f"wrote {len(people)} synthetic employees to {OUT}")


if __name__ == "__main__":
    main()
