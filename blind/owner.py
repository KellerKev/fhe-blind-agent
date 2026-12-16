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
from decimal import Decimal
from fractions import Fraction

from . import backend as fhe
from . import store as st
from .tools import evaluate_plain

ENCRYPTED = ["hours", "hourly_rate_eur", "bonus_eur", "bonus_received"]
PLAIN = ["employee_id", "department", "job_level", "gender"]
UNITS = {"hours": "hours per week", "hourly_rate_eur": "gross EUR per hour",
         "bonus_eur": "EUR per year (0 if none)", "bonus_received": "1 if any bonus, else 0"}

# Values are encrypted as exact integers in these units. Both tables are
# published to the compute side: they describe the schema, not the data.
DENOMINATORS = {"hours": 10, "hourly_rate_eur": 100, "bonus_eur": 1, "bonus_received": 1}
LIMITS = {"hours": 100, "hourly_rate_eur": 1000, "bonus_eur": 1_000_000, "bonus_received": 1}


def read_table():
    """Return rows, exact values (Fractions) per encrypted column, plaintext columns."""
    with st.DATA.open() as f:
        rows = list(csv.DictReader(f))
    table = {c: [Fraction(Decimal(r[c])) for r in rows] for c in ENCRYPTED}
    plain = {c: [r[c] for r in rows] for c in PLAIN}
    return rows, table, plain


def to_units(column: str, values: list[Fraction]) -> list[int]:
    """Exact conversion to integers; refuses values that do not fit the schema."""
    out = []
    for v in values:
        scaled = v * DENOMINATORS[column]
        if scaled.denominator != 1:
            sys.exit(f"{column}: {float(v)} has more decimals than the unit 1/{DENOMINATORS[column]}")
        if abs(v) > LIMITS[column]:
            sys.exit(f"{column}: {float(v)} exceeds the published limit {LIMITS[column]}")
        out.append(int(scaled))
    return out


def fmt_exact(x: Fraction) -> str:
    """Exact decimal if it terminates within 6 places, else rounded with the fraction."""
    for places in range(0, 7):
        if (x * 10**places).denominator == 1:
            return f"{x:,.{places}f}" if places else f"{int(x):,}"
    return f"{float(x):,.6f}... (exactly {x.numerator}/{x.denominator})"


def cmd_init(args) -> None:
    if not st.DATA.exists():
        sys.exit(f"{st.DATA} missing: run `python -m blind.make_data` first")
    if st.STORE.exists():
        if not args.force:
            sys.exit(f"{st.STORE} exists; use --force to replace it")
        shutil.rmtree(st.STORE)
    rows, table, plain = read_table()

    be = fhe.create_owner(rows=len(rows))
    st.save_public(be.export_public())
    st.KEYS.mkdir(parents=True, exist_ok=True)
    (st.KEYS / "secret.bin").write_bytes(be.export_secret())

    (st.STORE / "columns").mkdir(parents=True, exist_ok=True)
    for c in ENCRYPTED:
        ints = to_units(c, table[c])
        (st.STORE / "columns" / f"{c}.ct").write_bytes(be.ct_to_bytes(be.encrypt(ints)))
    (st.STORE / "plain.json").write_text(json.dumps({
        "rows": len(rows), "columns": plain, "encrypted_columns": ENCRYPTED, "units": UNITS,
        "denominators": DENOMINATORS,
        "bounds": {c: LIMITS[c] * DENOMINATORS[c] for c in ENCRYPTED},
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
        if r.get("risk"):
            print(f"           WARNING: {r['risk']}")


def _decrypt(r: dict, be, table, plain) -> tuple[Fraction, Fraction]:
    """Decrypt one request's handle and recompute it from the plaintext table."""
    meta = json.loads((st.STORE / "handles" / f"{r['handle']}.json").read_text())
    ct = be.ct_from_bytes((st.STORE / "handles" / f"{r['handle']}.ct").read_bytes())
    value = Fraction(int(be.decrypt(ct)[0]), meta["denom"])
    return value, evaluate_plain(meta["tree"], table, plain)


def _open(r: dict, be, table, plain) -> tuple[Fraction, Fraction]:
    """Decrypt, recompute from the original table, and release only on an exact match.

    The server is not trusted to compute correctly: it could return any
    ciphertext. HR has the original data, so every result is checked before it
    is released. A mismatch is withheld and reported as possible tampering.
    """
    value, expected = _decrypt(r, be, table, plain)
    if value == expected:
        r["status"] = "revealed"
        r["value"] = f"{value.numerator}/{value.denominator}"
        r["identical"] = True
    else:
        r["status"] = "mismatch"
        r["mismatch"] = ("the server's result does not match the original data "
                         f"(off by {float(value - expected):.6g}); not released")
    return value, expected


def decide(index: int, approve: bool) -> dict:
    """HR's decision on one request (by its position in the queue), for the UI.

    Returns the request; when approved, either revealed with its exact value
    or withheld as a mismatch (see ``_open``).
    """
    reqs = _requests()
    r = reqs[index]
    if r["status"] != "pending":
        return r
    if not approve:
        r["status"] = "refused"
    else:
        _, table, plain = read_table()
        _open(r, st.owner_backend(), table, plain)
    _write_requests(reqs)
    return r


def cmd_reveal(args) -> list[tuple[str, Fraction, Fraction]]:
    """Decide on every pending request.

    Interactive: ask for each. ``--yes``: approve every request the auditor did
    not flag and refuse every flagged one (the safe default for demos and tests).
    """
    be = st.owner_backend()
    _, table, plain = read_table()
    reqs = _requests()
    results = []
    say = getattr(args, "say", print)
    for r in reqs:
        if r["status"] != "pending":
            continue
        say(f"\n{r['handle']}: {r['label']}\n  recipe: {r['recipe']}")
        if r.get("risk"):
            say(f"  WARNING: {r['risk']}")
        if args.yes:
            ok = not r.get("risk")
        else:
            default = "y/N"
            ok = input(f"  decrypt? [{default}] ").strip().lower() == "y"
        if not ok:
            r["status"] = "refused"
            say("  refused" + (" (privacy risk)" if r.get("risk") else ""))
            continue
        value, expected = _open(r, be, table, plain)
        if r["status"] == "mismatch":
            say(f"  WITHHELD: {r['mismatch']}. The server may have tampered with it.")
            continue
        say(f"  decrypted:               {fmt_exact(value)}")
        say(f"  plaintext recomputation: {fmt_exact(expected)}   (identical, released)")
        results.append((r["handle"], value, expected))
    _write_requests(reqs)
    if not results:
        say("no values revealed")
    return results


def cmd_report(args) -> None:
    from .report import build_report

    path = build_report()
    print(f"report written to {path}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init")
    p.add_argument("--force", action="store_true")
    sub.add_parser("requests")
    sub.add_parser("report")
    p = sub.add_parser("reveal")
    p.add_argument("--yes", action="store_true",
                   help="approve every unflagged request, refuse flagged ones")
    args = ap.parse_args()
    {"init": cmd_init, "requests": cmd_requests, "reveal": cmd_reveal,
     "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    main()
