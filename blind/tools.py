"""The blind tools: an agent can compute with them, but never read a value.

Every tool takes column names or handle ids and returns a new handle id plus
a description. No tool returns a number derived from encrypted data. The only
way to a value is ``request_reveal``, which queues a request for the data
owner, who sees the full recipe before deciding to decrypt.

The tool surface *is* the privacy policy:
  * there is no tool that selects a single row;
  * groups (any mix of department, job level and gender) smaller than
    MIN_GROUP people are refused;
  * vectors (one value per employee) can be computed on but not revealed;
  * every reveal request is audited against earlier ones, so two allowed
    numbers cannot be subtracted to single someone out (see ``audit.py``).

Encrypted columns are packed one value per slot, rows 0..R-1, zeros after.

Exactness: values are encrypted with BFV as integers in a fixed unit (tenths
of an hour, cents, whole euros). Each handle carries two pieces of plaintext
metadata that never depend on the data:

  * ``denom``: the real value is the decrypted integer divided by this
    (1.09 USD per EUR becomes x 109 / 100, a mean becomes a sum / head count);
  * ``bound``: the largest absolute integer the value can reach, derived from
    the published column limits. An operation whose bound would leave BFV's
    exact range is refused, so a result can never wrap around silently.
"""

from __future__ import annotations

import json
import math
import re
import time
from decimal import Decimal
from fractions import Fraction

import numpy as np

from . import audit
from . import store as st

MIN_GROUP = 5
GROUP_ATTRS = ["department", "job_level", "gender"]
ANY = "ANY"


class ToolError(Exception):
    """A tool call the agent should correct (reported back as is_error)."""


_REF = {"type": "string", "description": "encrypted column name or handle id"}
_GROUP_PROPS = {
    "department": {"type": "string", "description": "a department, or 'ANY'"},
    "job_level": {"type": "string", "description": "a job level, or 'ANY'"},
    "gender": {"type": "string", "description": "a gender code, or 'ANY'"},
}

TOOLS = [
    {
        "name": "describe_dataset",
        "description": (
            "List the dataset's columns, which are encrypted and which are plaintext, "
            "the row count, the groups (departments, job levels, genders) with head "
            "counts, the units, and how many multiplications a fresh column can still "
            "go through. Call this first."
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
        "input_schema": {"type": "object", "properties": {"a": _REF, "b": _REF},
                         "required": ["a", "b"], "additionalProperties": False},
        "strict": True,
    },
    {
        "name": "add",
        "description": (
            "Add two values of the same kind: two vectors element by element, or two "
            "scalars. Uses no multiplication level. Returns a new handle."
        ),
        "input_schema": {"type": "object", "properties": {"a": _REF, "b": _REF},
                         "required": ["a", "b"], "additionalProperties": False},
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
                "source": _REF,
                "factor": {"type": "number"},
                "note": {"type": "string", "description": "what the factor means, e.g. 'EUR to USD'"},
            },
            "required": ["source", "factor", "note"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "filter_group",
        "description": (
            "Keep only the rows of one group in a per-employee vector (other rows become "
            "zero). A group is any combination of department, job level and gender; use "
            f"'ANY' for attributes you do not restrict. Refused for groups smaller than "
            f"{MIN_GROUP} people. Uses one multiplication level."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"source": _REF, **_GROUP_PROPS},
            "required": ["source", *GROUP_ATTRS],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "sum",
        "description": "Sum a per-employee vector into one scalar. Uses no multiplication level.",
        "input_schema": {"type": "object", "properties": {"source": _REF},
                         "required": ["source"], "additionalProperties": False},
        "strict": True,
    },
    {
        "name": "mean",
        "description": (
            "Average a per-employee vector over one group (any combination of department, "
            "job level and gender; 'ANY' for attributes you do not restrict, all 'ANY' for "
            f"everyone). Refused for groups smaller than {MIN_GROUP} people. Uses one "
            "multiplication level for a group, none for everyone. Returns a scalar handle."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"source": _REF, **_GROUP_PROPS},
            "required": ["source", *GROUP_ATTRS],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "request_reveal",
        "description": (
            "Ask the data owner to decrypt a scalar handle. You will not see the value: "
            "the request is queued with its full recipe, and the owner decides. Give a "
            "short label saying what the number is. Requests that, combined with earlier "
            "ones, could single people out are flagged and normally refused."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"handle": {"type": "string"}, "label": {"type": "string"}},
            "required": ["handle", "label"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]


def group_text(group: dict) -> str:
    parts = [f"{k} = {v}" for k, v in group.items()]
    return ", ".join(parts) if parts else "everyone"


def group_rows(group: dict, attrs: dict[str, list[str]]) -> list[bool]:
    n = len(attrs["employee_id"])
    return [all(attrs[k][i] == v for k, v in group.items()) for i in range(n)]


class BlindTools:
    """Compute side. Loads public material and ciphertexts, never the secret key."""

    def __init__(self):
        self.be = st.compute_backend()
        self.plain = st.load_plain()
        self.rows = self.plain["rows"]
        self.attrs = self.plain["columns"]
        (st.STORE / "handles").mkdir(exist_ok=True)

    # -- plumbing -------------------------------------------------------------
    def _next_id(self) -> str:
        ids = [int(m.group(1)) for p in (st.STORE / "handles").iterdir()
               if (m := re.fullmatch(r"h(\d+)\.json", p.name))]
        return f"h{max(ids, default=0) + 1}"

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
            if ref in self.attrs:
                raise ToolError(f"'{ref}' is a plaintext column; only encrypted columns ({known}) "
                                "can be computed on. Use it in a group instead.")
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

    def _group(self, department: str, job_level: str, gender: str, allow_everyone: bool):
        """Validate a group; return (group dict, 0/1 mask, head count)."""
        group = {}
        for attr, value in zip(GROUP_ATTRS, (department, job_level, gender)):
            if value == ANY:
                continue
            known = sorted(set(self.attrs[attr]))
            if value not in known:
                raise ToolError(f"unknown {attr} '{value}'. Known: {known} (or 'ANY')")
            group[attr] = value
        if not group and not allow_everyone:
            raise ToolError("give at least one of department, job_level, gender (not all 'ANY')")
        rows = group_rows(group, self.attrs)
        count = sum(rows)
        if count < MIN_GROUP:
            raise ToolError(f"refused: the group ({group_text(group)}) has fewer than "
                            f"{MIN_GROUP} people")
        return group, np.array(rows, dtype=np.int64), count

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

    def _guard(self, fn, *args):
        try:
            return fn(*args)
        except Exception as e:  # depth budget and backend errors become tool errors
            from .backend import DepthExceeded
            if isinstance(e, DepthExceeded):
                raise ToolError(f"out of multiplication levels: {e}. Reorder the steps "
                                "(for example filter before multiplying) or use fewer scale calls.")
            raise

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

    def _sum_slots(self, ct):
        k = 1
        while k < self.rows:
            ct = self.be.add(ct, self.be.rotate(ct, k))
            k *= 2
        return ct

    # -- tools ----------------------------------------------------------------
    def describe_dataset(self) -> dict:
        groups = {a: {v: self.attrs[a].count(v) for v in sorted(set(self.attrs[a]))}
                  for a in GROUP_ATTRS}
        return {
            "rows": self.rows,
            "encrypted_columns": self.plain["encrypted_columns"],
            "plaintext_columns": list(self.attrs),
            "groups": groups,
            "units": self.plain.get("units", {}),
            "levels_per_fresh_column": self.be.depth,
            "min_group_size": MIN_GROUP,
            "note": "You can compute on encrypted columns but never read them. Use "
                    "request_reveal for the final scalars. Arithmetic is exact (encrypted "
                    "integers), so revealed numbers are not rounded. Groups can combine "
                    "department, job_level and gender.",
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

    def filter_group(self, source: str, department: str, job_level: str, gender: str) -> dict:
        c, m = self._load(source)
        self._need(m, "vector", "filter_group")
        group, mask, _ = self._group(department, job_level, gender, allow_everyone=False)
        ct = self._guard(self.be.mul_plain, c, mask)
        return self._save(ct, "vector", f"{m['recipe']} where {group_text(group)}",
                          {"op": "filter", "group": group, "args": [m["tree"]]},
                          m["denom"], m["bound"])

    def sum(self, source: str) -> dict:
        c, m = self._load(source)
        self._need(m, "vector", "sum")
        bound = self._check_range(m["bound"] * self.rows, "this total")
        return self._save(self._sum_slots(c), "scalar", f"sum({m['recipe']})",
                          {"op": "sum", "args": [m["tree"]]}, m["denom"], bound)

    def mean(self, source: str, department: str, job_level: str, gender: str) -> dict:
        c, m = self._load(source)
        self._need(m, "vector", "mean")
        group, mask, count = self._group(department, job_level, gender, allow_everyone=True)
        if group:
            c = self._guard(self.be.mul_plain, c, mask)
        # Encrypted sum; the head count is plaintext metadata and goes into the denominator.
        bound = self._check_range(m["bound"] * count, "this total")
        ct = self._sum_slots(c)
        return self._save(ct, "scalar", f"mean({m['recipe']}, {group_text(group)})",
                          {"op": "mean", "group": group, "args": [m["tree"]]},
                          m["denom"] * count, bound)

    def _requests(self) -> list[dict]:
        p = st.STORE / "reveal_requests.jsonl"
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]

    def request_reveal(self, handle: str, label: str) -> dict:
        _, m = self._load(handle)
        if m["kind"] != "scalar":
            raise ToolError("only scalars can be revealed; per-employee vectors stay encrypted. "
                            "Use sum or mean first.")
        earlier = []
        # Withheld mismatches count as revealed here: fail closed.
        for r in self._requests():
            if r["status"] == "refused" or (r.get("risk") and r["status"] != "revealed"):
                continue
            meta = json.loads((st.STORE / "handles" / f"{r['handle']}.json").read_text())
            earlier.append({"handle": r["handle"], "label": r["label"], "tree": meta["tree"]})
        # The same handle, or the same computation under another handle, is queued once.
        same = json.dumps(m["tree"], sort_keys=True)
        for e in earlier:
            if e["handle"] == handle or json.dumps(e["tree"], sort_keys=True) == same:
                return {"queued": True, "handle": e["handle"], "duplicate": True,
                        "message": f"Already queued as {e['handle']} ('{e['label']}'), the same "
                                   "computation; not queued again."}
        flag = audit.check(handle, m["tree"], earlier, self.plain, MIN_GROUP)
        req = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "handle": handle,
               "label": label, "recipe": m["recipe"], "status": "pending",
               "risk": flag[1] if flag else None}
        with (st.STORE / "reveal_requests.jsonl").open("a") as f:
            f.write(json.dumps(req) + "\n")
        out = {"queued": True, "handle": handle,
               "message": "Queued for the data owner. You will not see the value."}
        if flag:
            out["flagged"] = (f"privacy risk: {flag[0]}. The owner will normally refuse "
                              "this request.")
        return out

    # -- dispatcher -----------------------------------------------------------
    def call(self, name: str, args: dict) -> dict:
        fn = getattr(self, name, None)
        if name.startswith("_") or fn is None or name not in {t["name"] for t in TOOLS}:
            raise ToolError(f"unknown tool '{name}'")
        return fn(**args)


# --------------------------------------------------------------------------- #
#  Exact recomputation on a plaintext table (owner side, and the auditor)
# --------------------------------------------------------------------------- #
def evaluate_plain(tree: dict, table: dict[str, list[Fraction]], attrs: dict[str, list[str]]):
    """Exact recomputation with fractions: per-employee lists or one Fraction."""
    op = tree["op"]
    if op == "column":
        return list(table[tree["name"]])
    args = [evaluate_plain(t, table, attrs) for t in tree.get("args", [])]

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
        keep = group_rows(tree["group"], attrs)
        return [x if k else Fraction(0) for x, k in zip(args[0], keep)]
    if op == "sum":
        return sum(args[0], Fraction(0))
    if op == "mean":
        keep = group_rows(tree["group"], attrs)
        sel = [x for x, k in zip(args[0], keep) if k]
        return sum(sel, Fraction(0)) / len(sel)
    raise ValueError(f"unknown op {op}")
