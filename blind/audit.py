"""Reveal auditor: catches attempts to single people out across reveals.

Every tool refuses groups smaller than MIN_GROUP. That alone is not enough:

  * differencing - "mean pay of Finance leads" (6 people) and "mean pay of
    Finance leads who are men" (5 people) are both allowed, but together they
    give away the pay of the one woman. The same works inside one reveal
    (total of the leads minus total of the men) or with a mix of means and sums;
  * combining    - the mean over everyone, over women and over men are each
    harmless; together they give away the total of the three people whose
    gender is X;
  * intersecting - filtering the rate by one group and the hours by another,
    then multiplying, leaves a product that covers only one person.

How it works
------------
Every number the tools can produce is linear in per-person quantities:

    value = sum over quantities q and people i of  W[q, i] * q_i

where a quantity is a column or a product of columns (hours * rate), and the
weights W follow from the recipe alone: group masks, 1/head count for means,
constants, signs. ``linear_form`` derives them exactly, with fractions, from
the recipe; no data is involved.

All reveals so far plus the new one form a matrix (one row per reveal, one
column per (quantity, person)). Columns with identical entries form "atoms":
no combination of reveals can tell them apart. A combination of reveals
singles people out exactly when it depends only on the columns of a few
atoms. For a set T of atoms covering fewer than MIN_GROUP people, such a
combination exists exactly when removing T's columns lowers the rank of the
matrix. The auditor checks every such T. If there are too many small atoms to
check exhaustively, it flags the request (fail closed).
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from itertools import combinations

MAX_SUBSETS = 20000

LinearForm = dict  # quantity key (tuple of column names) -> list[Fraction] per person


def _mask(group: dict, attrs: dict) -> list[int]:
    n = len(attrs["employee_id"])
    return [1 if all(attrs[k][i] == v for k, v in group.items()) else 0 for i in range(n)]


def _scale(f: LinearForm, k) -> LinearForm:
    return {q: [k * x for x in w] for q, w in f.items()}


def _add(a: LinearForm, b: LinearForm) -> LinearForm:
    out = {q: list(w) for q, w in a.items()}
    for q, w in b.items():
        out[q] = [x + y for x, y in zip(out[q], w)] if q in out else list(w)
    return out


def linear_form(tree: dict, attrs: dict) -> LinearForm:
    """Exact weights of a recipe over (quantity, person). For a per-person vector,
    entry i is sum_q W[q,i] q_i; for a scalar, the value is the sum over i."""
    op = tree["op"]
    n = len(attrs["employee_id"])
    if op == "column":
        return {(tree["name"],): [Fraction(1)] * n}
    args = [linear_form(t, attrs) for t in tree.get("args", [])]
    if op == "filter":
        m = _mask(tree["group"], attrs)
        return {q: [x * mi for x, mi in zip(w, m)] for q, w in args[0].items()}
    if op == "scale":
        return _scale(args[0], Fraction(Decimal(tree["factor"])))
    if op == "add":
        return _add(args[0], args[1])
    if op == "sum":
        return args[0]
    if op == "mean":
        m = _mask(tree["group"], attrs)
        count = sum(m)
        return {q: [x * mi / count for x, mi in zip(w, m)] for q, w in args[0].items()}
    if op == "multiply":
        out: LinearForm = {}
        for qa, wa in args[0].items():
            for qb, wb in args[1].items():
                out = _add(out, {tuple(sorted(qa + qb)): [x * y for x, y in zip(wa, wb)]})
        return out
    raise ValueError(f"unknown op {op}")


def _rank(rows: list[list[Fraction]]) -> int:
    m = [list(r) for r in rows if any(r)]
    rank, col = 0, 0
    ncols = len(m[0]) if m else 0
    while rank < len(m) and col < ncols:
        pivot = next((r for r in range(rank, len(m)) if m[r][col] != 0), None)
        if pivot is None:
            col += 1
            continue
        m[rank], m[pivot] = m[pivot], m[rank]
        for r in range(len(m)):
            if r != rank and m[r][col] != 0:
                f = m[r][col] / m[rank][col]
                m[r] = [a - f * b for a, b in zip(m[r], m[rank])]
        rank += 1
        col += 1
    return rank


def _left_null_space(rows: list[list[Fraction]]) -> list[list[Fraction]]:
    """Basis of {lam : lam . rows == 0} (combinations of reveals that cancel out)."""
    k = len(rows)
    m = len(rows[0]) if rows else 0
    # Solve A^T lam = 0 with A^T of shape (m x k): row-reduce A^T.
    at = [[rows[r][c] for r in range(k)] for c in range(m)]
    pivots, rank = [], 0
    for col in range(k):
        piv = next((r for r in range(rank, len(at)) if at[r][col] != 0), None)
        if piv is None:
            continue
        at[rank], at[piv] = at[piv], at[rank]
        inv = at[rank][col]
        at[rank] = [x / inv for x in at[rank]]
        for r in range(len(at)):
            if r != rank and at[r][col] != 0:
                f = at[r][col]
                at[r] = [a - f * b for a, b in zip(at[r], at[rank])]
        pivots.append(col)
        rank += 1
    basis = []
    for free in (c for c in range(k) if c not in pivots):
        v = [Fraction(0)] * k
        v[free] = Fraction(1)
        for i, pc in enumerate(pivots):
            v[pc] = -at[i][free]
        basis.append(v)
    return basis


def find_leak(forms: list[LinearForm], min_group: int):
    """People that some combination of the reveals isolates.

    Returns (people, involved reveal indices), [] if too complex to rule out, or None.
    """
    keys = sorted({q for f in forms for q in f})
    n = len(next(iter(next(f for f in forms if f).values())))
    atoms: dict[tuple, list[tuple]] = {}
    for q in keys:
        for i in range(n):
            col = tuple(f[q][i] if q in f else 0 for f in forms)
            if any(col):
                atoms.setdefault(col, []).append((q, i))
    akeys = list(atoms)
    people = [frozenset(i for _, i in atoms[k]) for k in akeys]
    W = [[k[r] for k in akeys] for r in range(len(forms))]
    full = _rank(W)
    small = [a for a in range(len(akeys)) if len(people[a]) < min_group]
    checked = 0
    for size in range(1, min_group):
        for T in combinations(small, size):
            who = frozenset().union(*(people[a] for a in T))
            if len(who) >= min_group:
                continue
            checked += 1
            if checked > MAX_SUBSETS:
                return []
            rest = [[row[a] for a in range(len(akeys)) if a not in T] for row in W]
            if _rank(rest) < full:
                # The combination that cancels everyone else but not T.
                for lam in _left_null_space(rest):
                    if any(sum(lam[r] * W[r][a] for r in range(len(W))) != 0 for a in T):
                        return sorted(who), [r for r in range(len(W)) if lam[r] != 0]
                return sorted(who), list(range(len(W)))
    return None


def check(handle: str, tree: dict, earlier: list[dict], plain: dict,
          min_group: int) -> tuple[str, str] | None:
    """Return (message for the agent, detail for the owner) if revealing ``handle``
    together with ``earlier`` reveals could single people out, else None.

    ``earlier``: dicts with handle, label, tree for previous requests that were
    neither refused nor flagged. Only the owner's detail names employee IDs.
    """
    attrs = plain["columns"]
    reqs = [r for r in earlier if r["handle"] != handle]
    new = linear_form(tree, attrs)
    found = find_leak([new], min_group)  # does this number alone single people out?
    if found is None:
        forms = [new] + [linear_form(r["tree"], attrs) for r in reqs]
        found = find_leak(forms, min_group)
    if found is None:
        return None
    if found == []:
        msg = "too many small groups to rule out singling people out"
        return msg, msg + "; review manually"
    leak, involved = found
    who = f"{len(leak)} {'person' if len(leak) == 1 else 'people'}"
    others = [reqs[r - 1]["handle"] for r in involved if r > 0]
    if not others:
        msg = f"this number depends on only {who}"
    else:
        listed = ", ".join(others[:3]) + (f" and {len(others) - 3} more" if len(others) > 3 else "")
        msg = f"combined with earlier reveals ({listed}) this isolates {who}"
    ids = attrs["employee_id"]
    return msg, f"{msg}: {', '.join(ids[i] for i in leak)}"
