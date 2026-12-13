"""The data owner: holds the secret key and decides what gets decrypted.

    python -m blind.owner init            # keys + encrypt data/employees.csv into store/
    python -m blind.owner requests        # list pending reveal requests with recipes
    python -m blind.owner reveal          # decide on each pending request (y/n)
    python -m blind.owner reveal --yes    # approve all (demo / tests)

On reveal, the owner also recomputes each recipe on the plaintext table and
shows both numbers, so the audience can see that the blind computation was right.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys

import numpy as np

from . import backend as fhe
from . import store as st
from .tools import evaluate_plain

ENCRYPTED = ["hours", "hourly_rate_usd", "bonus_eur"]
PLAIN = ["employee_id", "department"]
UNITS = {"hours": "hours per week", "hourly_rate_usd": "USD per hour", "bonus_eur": "EUR per year"}


def read_table():
    with st.DATA.open() as f:
        rows = list(csv.DictReader(f))
    table = {c: np.array([float(r[c]) for r in rows]) for c in ENCRYPTED}
    plain = {c: [r[c] for r in rows] for c in PLAIN}
    return rows, table, plain


def cmd_init(args) -> None:
    if not st.DATA.exists():
        sys.exit(f"{st.DATA} missing: run `python -m blind.make_data` first")
    if st.STORE.exists():
        if not args.force:
            sys.exit(f"{st.STORE} exists; use --force to replace it")
        shutil.rmtree(st.STORE)
    rows, table, plain = read_table()

    be = fhe.create_owner()
    st.save_public(be.export_public())
    st.KEYS.mkdir(parents=True, exist_ok=True)
    (st.KEYS / "secret.bin").write_bytes(be.export_secret())

    (st.STORE / "columns").mkdir(parents=True, exist_ok=True)
    for c in ENCRYPTED:
        (st.STORE / "columns" / f"{c}.ct").write_bytes(be.ct_to_bytes(be.encrypt(table[c])))
    (st.STORE / "plain.json").write_text(json.dumps({
        "rows": len(rows), "columns": plain, "encrypted_columns": ENCRYPTED, "units": UNITS,
    }, indent=2))

    print(f"backend: {be.name}")
    print(f"encrypted {len(ENCRYPTED)} columns x {len(rows)} rows into {st.STORE}/")
    for p in sorted((st.STORE / "public").iterdir()):
        print(f"  public/{p.name:<16} {p.stat().st_size/1e6:7.2f} MB")
    for p in sorted((st.STORE / "columns").iterdir()):
        print(f"  columns/{p.name:<15} {p.stat().st_size/1e6:7.2f} MB")
    print(f"secret key kept in {st.KEYS}/ (never copy it to the compute side)")


def _requests() -> list[dict]:
    p = st.STORE / "reveal_requests.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def _write_requests(reqs: list[dict]) -> None:
    (st.STORE / "reveal_requests.jsonl").write_text("".join(json.dumps(r) + "\n" for r in reqs))


def cmd_requests(args) -> None:
    for r in _requests():
        print(f"[{r['status']:<8}] {r['handle']:<4} {r['label']}\n           recipe: {r['recipe']}")


def cmd_reveal(args) -> list[tuple[str, float, float]]:
    be = st.owner_backend()
    _, table, plain = read_table()
    reqs = _requests()
    results = []
    for r in reqs:
        if r["status"] != "pending":
            continue
        print(f"\n{r['handle']}: {r['label']}\n  recipe: {r['recipe']}")
        ok = args.yes or input("  decrypt? [y/N] ").strip().lower() == "y"
        if not ok:
            r["status"] = "refused"
            print("  refused")
            continue
        meta = json.loads((st.STORE / "handles" / f"{r['handle']}.json").read_text())
        ct = be.ct_from_bytes((st.STORE / "handles" / f"{r['handle']}.ct").read_bytes())
        value = float(be.decrypt(ct)[0])
        expected = evaluate_plain(meta["tree"], table, plain["department"])
        r["status"] = "revealed"
        print(f"  decrypted:              {value:,.4f}")
        print(f"  plaintext recomputation: {expected:,.4f}   (difference {abs(value-expected):.1e})")
        results.append((r["handle"], value, expected))
    _write_requests(reqs)
    if not results:
        print("no pending requests")
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init")
    p.add_argument("--force", action="store_true")
    sub.add_parser("requests")
    p = sub.add_parser("reveal")
    p.add_argument("--yes", action="store_true", help="approve every pending request")
    args = ap.parse_args()
    {"init": cmd_init, "requests": cmd_requests, "reveal": cmd_reveal}[args.cmd](args)


if __name__ == "__main__":
    main()
