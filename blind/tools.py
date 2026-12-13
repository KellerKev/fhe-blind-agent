"""The blind tools: an agent can compute with them, but never read a value.

Every tool takes column names or handle ids and returns a new handle id plus
a description. No tool returns a number derived from encrypted data. The only
way to a value is ``request_reveal``, which queues a request for the data
owner, who sees the full recipe before deciding to decrypt.

The tool surface *is* the privacy policy:
  * there is no tool that selects a single row;
  * ``filter_department`` refuses groups smaller than MIN_GROUP rows;
  * vectors (one value per employee) can be computed on but not revealed.

Encrypted columns are packed one value per slot, rows 0..R-1, zeros after.

Exactness: values are encrypted with BFV as integers in a fixed unit (tenths
of an hour, cents, whole euros). Each handle carries two pieces of plaintext
metadata that never depend on the data:

  * ``denom``: the real value is the decrypted integer divided by this
    (0.92 EUR per USD becomes x 23 / 25, a mean becomes a sum / count);
  * ``bound``: the largest absolute integer the value can reach, derived from
    the published column limits. An operation whose bound would leave BFV's
    exact range is refused, so a result can never wrap around silently.
"""

from __future__ import annotations

import json
import math
import time
from decimal import Decimal
from fractions import Fraction

import numpy as np

from . import store as st

MIN_GROUP = 5


class ToolError(Exception):
    """A tool call the agent should correct (reported back as is_error)."""


TOOLS = [
    {
        "name": "describe_dataset",
        "description": (
            "List the dataset's columns, which are encrypted and which are plaintext, "
            "the row count, the departments, and how many multiplications a fresh "
            "column can still go through. Call this first."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [],
                         "additionalProperties": False},
        "strict": True,
    },
    {
        "name": "multiply",
        "description": (
            "Multiply two per-employee vectors element by element (for example hours "
            "times hourly rate). Inputs are encrypted column names or vector handles. "
            "Uses one multiplication level. Returns a new vector handle."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "a": {"type": "string", "description": "column name or handle id"},
                "b": {"type": "string", "description": "column name or handle id"},
            },
            "required": ["a", "b"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "add",
        "description": (
            "Add two values of the same kind: two vectors element by element, or two "
            "scalars. Uses no multiplication level. Returns a new handle."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "a": {"type": "string", "description": "column name or handle id"},
                "b": {"type": "string", "description": "column name or handle id"},
            },
            "required": ["a", "b"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "scale",
        "description": (
            "Multiply a vector or scalar by a known plaintext constant, such as an "
            "exchange rate or a unit conversion (at most 6 decimals). Uses one "
            "multiplication level."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "column name or handle id"},
                "factor": {"type": "number"},
                "note": {"type": "string", "description": "what the factor means, e.g. 'USD to EUR'"},
            },
            "required": ["source", "factor", "note"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "filter_department",
        "description": (
            "Keep only the rows of one department in a per-employee vector (other rows "
            "become zero). Refused for departments with fewer than "
            f"{MIN_GROUP} employees. Uses one multiplication level."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "column name or vector handle"},
                "department": {"type": "string"},
            },
            "required": ["source", "department"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "sum",
        "description": "Sum a per-employee vector into one scalar. Uses no multiplication level.",
        "input_schema": {
            "type": "object",
            "properties": {"source": {"type": "string", "description": "column name or vector handle"}},
            "required": ["source"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "mean",
        "description": (
            "Average a per-employee vector over one department, or over everyone with "
            "department 'ALL'. Same group-size rule as filter_department. Uses one "
            "multiplication level for a department, none for 'ALL'. Returns a scalar handle."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "column name or vector handle"},
                "department": {"type": "string", "description": "a department name or 'ALL'"},
            },
            "required": ["source", "department"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "request_reveal",
        "description": (
            "Ask the data owner to decrypt a scalar handle. You will not see the value: "
            "the request is queued with its full recipe, and the owner decides. Give a "
            "short label saying what the number is."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "handle": {"type": "string"},
                "label": {"type": "string"},
            },
            "required": ["handle", "label"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]


class BlindTools:
    """Compute side. Loads public material and ciphertexts, never the secret key."""

    def __init__(self):
        self.be = st.compute_backend()
        self.plain = st.load_plain()
        self.rows = self.plain["rows"]
        self.depts = self.plain["columns"]["department"]
        (st.STORE / "handles").mkdir(exist_ok=True)

    # -- plumbing -------------------------------------------------------------
    def _next_id(self) -> str:
        n = len(list((st.STORE / "handles").glob("h*.json"))) + 1
        return f"h{n}"

    def _load(self, ref: str):
        """Return (ciphertext, meta) for a column name or handle id."""
        if ref in self.plain["encrypted_columns"]:
            ct = self.be.ct_from_bytes((st.STORE / "columns" / f"{ref}.ct").read_bytes())
            return ct, {"kind": "vector", "recipe": ref, "tree": {"op": "column", "name": ref},
                        "denom": self.plain["denominators"][ref],
                        "bound": self.plain["bounds"][ref]}
        p = st.STORE / "handles" / f"{ref}.json"
        if not p.exists():
            known = ", ".join(self.plain["encrypted_columns"])
            if ref in self.plain["columns"]:
                raise ToolError(f"'{ref}' is a plaintext column; only encrypted columns ({known}) can be computed on")
            raise ToolError(f"unknown column or handle '{ref}'. Encrypted columns: {known}")
        meta = json.loads(p.read_text())
        ct = self.be.ct_from_bytes((st.STORE / "handles" / f"{ref}.ct").read_bytes())
        return ct, meta

    def _save(self, ct, kind: str, recipe: str, tree: dict, denom: int, bound: int) -> dict:
        hid = self._next_id()
        levels_left = self.be.depth - self.be.level(ct)
        meta = {"handle": hid, "kind": kind, "recipe": recipe, "tree": tree,
                "levels_left": levels_left, "denom": int(denom), "bound": int(bound)}
        (st.STORE / "handles" / f"{hid}.ct").write_bytes(self.be.ct_to_bytes(ct))
        (st.STORE / "handles" / f"{hid}.json").write_text(json.dumps(meta, indent=2))
        return {"handle": hid, "kind": kind, "recipe": recipe, "levels_left": levels_left}

    def _mask(self, department: str) -> np.ndarray:
        if department not in set(self.depts):
            raise ToolError(f"unknown department '{department}'. Known: {sorted(set(self.depts))}")
        mask = np.array([1.0 if d == department else 0.0 for d in self.depts])
        if mask.sum() < MIN_GROUP:
            raise ToolError(f"refused: '{department}' has fewer than {MIN_GROUP} employees")
        return mask

    def _need(self, meta: dict, kind: str, what: str) -> None:
        if meta["kind"] != kind:
            raise ToolError(f"{what} needs a {kind}, got a {meta['kind']} ({meta['recipe']})")

    def _check_range(self, bound: int, what: str) -> int:
        """Refuse anything that could leave BFV's exact range (-t/2, t/2)."""
        limit = (self.be.t - 1) // 2
        if bound > limit:
            raise ToolError(
                f"refused: {what} could reach {bound:.3e} in internal units, beyond the exact "
                f"range of {limit:.3e}; the result could be wrong. Use fewer multiplications "
                "or a smaller factor.")
        return bound

    def _match_denoms(self, ca, ma, cb, mb):
        """Bring two values to a common denominator (integer constant multiplications)."""
        da, db = ma["denom"], mb["denom"]
        if da == db:
            return ca, ma["bound"], cb, mb["bound"], da
        common = da * db // math.gcd(da, db)
        ba, bb = ma["bound"], mb["bound"]
        if common != da:
            ba = self._check_range(ba * (common // da), "aligning the units")
            ca = self._guard(self.be.mul_const, ca, common // da)
        if common != db:
            bb = self._check_range(bb * (common // db), "aligning the units")
            cb = self._guard(self.be.mul_const, cb, common // db)
        return ca, ba, cb, bb, common

    def _guard(self, fn, *args):
        try:
            return fn(*args)
        except Exception as e:  # depth budget and backend errors become tool errors
            from .backend import DepthExceeded
            if isinstance(e, DepthExceeded):
                raise ToolError(f"out of multiplication levels: {e}. Reorder the steps "
                                "(for example filter before multiplying) or use fewer scale calls.")
            raise

    # -- tools ----------------------------------------------------------------
    def describe_dataset(self) -> dict:
        counts = {d: self.depts.count(d) for d in sorted(set(self.depts))}
        return {
            "rows": self.rows,
            "encrypted_columns": self.plain["encrypted_columns"],
            "plaintext_columns": list(self.plain["columns"]),
            "departments": counts,
            "units": self.plain.get("units", {}),
            "levels_per_fresh_column": self.be.depth,
            "min_group_size": MIN_GROUP,
            "note": "You can compute on encrypted columns but never read them. "
                    "Use request_reveal for the final scalars. Arithmetic is exact "
                    "(encrypted integers), so revealed numbers are not rounded.",
        }

    def multiply(self, a: str, b: str) -> dict:
        ca, ma = self._load(a)
        cb, mb = self._load(b)
        self._need(ma, "vector", "multiply")
        self._need(mb, "vector", "multiply")
        bound = self._check_range(ma["bound"] * mb["bound"], "this product")
        ct = self._guard(self.be.mul, ca, cb)
        return self._save(ct, "vector", f"({ma['recipe']} * {mb['recipe']})",
                          {"op": "multiply", "args": [ma["tree"], mb["tree"]]},
                          ma["denom"] * mb["denom"], bound)

    def add(self, a: str, b: str) -> dict:
        ca, ma = self._load(a)
        cb, mb = self._load(b)
        if ma["kind"] != mb["kind"]:
            raise ToolError(f"cannot add a {ma['kind']} and a {mb['kind']}")
        ca, ba, cb, bb, denom = self._match_denoms(ca, ma, cb, mb)
        bound = self._check_range(ba + bb, "this sum")
        ct = self.be.add(ca, cb)
        return self._save(ct, ma["kind"], f"({ma['recipe']} + {mb['recipe']})",
                          {"op": "add", "args": [ma["tree"], mb["tree"]]}, denom, bound)

    def scale(self, source: str, factor: float, note: str) -> dict:
        c, m = self._load(source)
        exact = Fraction(Decimal(repr(float(factor))))
        if exact.denominator > 10**6:
            raise ToolError("give the factor with at most 6 decimals")
        bound = self._check_range(m["bound"] * abs(exact.numerator), "this scaled value")
        ct = self._guard(self.be.mul_const, c, exact.numerator)
        return self._save(ct, m["kind"], f"{m['recipe']} * {factor} [{note}]",
                          {"op": "scale", "factor": str(Decimal(repr(float(factor)))),
                           "args": [m["tree"]]},
                          m["denom"] * exact.denominator, bound)

    def filter_department(self, source: str, department: str) -> dict:
        c, m = self._load(source)
        self._need(m, "vector", "filter_department")
        mask = self._mask(department).astype(np.int64)
        ct = self._guard(self.be.mul_plain, c, mask)
        return self._save(ct, "vector", f"{m['recipe']} where department = {department}",
                          {"op": "filter", "department": department, "args": [m["tree"]]},
                          m["denom"], m["bound"])

    def _sum_slots(self, ct):
        k = 1
        while k < self.rows:
            ct = self.be.add(ct, self.be.rotate(ct, k))
            k *= 2
        return ct

    def sum(self, source: str) -> dict:
        c, m = self._load(source)
        self._need(m, "vector", "sum")
        bound = self._check_range(m["bound"] * self.rows, "this total")
        return self._save(self._sum_slots(c), "scalar", f"sum({m['recipe']})",
                          {"op": "sum", "args": [m["tree"]]}, m["denom"], bound)

    def mean(self, source: str, department: str) -> dict:
        c, m = self._load(source)
        self._need(m, "vector", "mean")
        if department == "ALL":
            count = self.rows
        else:
            mask = self._mask(department).astype(np.int64)
            count = int(mask.sum())
            c = self._guard(self.be.mul_plain, c, mask)
        # Encrypted sum; the count is plaintext metadata and goes into the denominator.
        bound = self._check_range(m["bound"] * count, "this total")
        ct = self._sum_slots(c)
        return self._save(ct, "scalar", f"mean({m['recipe']}, department = {department})",
                          {"op": "mean", "department": department, "args": [m["tree"]]},
                          m["denom"] * count, bound)

    def request_reveal(self, handle: str, label: str) -> dict:
        _, m = self._load(handle)
        if m["kind"] != "scalar":
            raise ToolError("only scalars can be revealed; per-employee vectors stay encrypted. "
                            "Use sum or mean first.")
        req = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "handle": handle,
               "label": label, "recipe": m["recipe"], "status": "pending"}
        with (st.STORE / "reveal_requests.jsonl").open("a") as f:
            f.write(json.dumps(req) + "\n")
        return {"queued": True, "handle": handle,
                "message": "Queued for the data owner. You will not see the value."}

    # -- dispatcher -----------------------------------------------------------
    def call(self, name: str, args: dict) -> dict:
        fn = getattr(self, name, None)
        if name.startswith("_") or fn is None or name not in {t["name"] for t in TOOLS}:
            raise ToolError(f"unknown tool '{name}'")
        return fn(**args)


# --------------------------------------------------------------------------- #
#  The owner can recompute any recipe on the plaintext table for comparison.
# --------------------------------------------------------------------------- #
def evaluate_plain(tree: dict, table: dict[str, list[Fraction]], depts: list[str]):
    """Exact recomputation with fractions: per-employee lists or one Fraction."""
    op = tree["op"]
    if op == "column":
        return list(table[tree["name"]])
    args = [evaluate_plain(t, table, depts) for t in tree.get("args", [])]

    def each(f, *xs):
        return f(*xs) if not isinstance(xs[0], list) else [f(*v) for v in zip(*xs)]

    if op == "multiply":
        return each(lambda x, y: x * y, args[0], args[1])
    if op == "add":
        return each(lambda x, y: x + y, args[0], args[1])
    if op == "scale":
        k = Fraction(Decimal(tree["factor"]))
        return each(lambda x: x * k, args[0])
    if op == "filter":
        return [x if d == tree["department"] else Fraction(0) for x, d in zip(args[0], depts)]
    if op == "sum":
        return sum(args[0], Fraction(0))
    if op == "mean":
        sel = [x for x, d in zip(args[0], depts) if tree["department"] in ("ALL", d)]
        return sum(sel, Fraction(0)) / len(sel)
    raise ValueError(f"unknown op {op}")
