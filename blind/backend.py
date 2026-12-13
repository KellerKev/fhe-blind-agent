"""Exact encrypted integers behind one small interface.

Payroll answers have to be right to the cent, so this project uses BFV, the
exact-integer FHE scheme, not CKKS (which is approximate). Every value is an
integer in a fixed unit (tenths of an hour, cents, whole euros); the tools in
``tools.py`` keep track of the unit as a plaintext denominator.

Two implementations share the same methods:

* ``PyfhelBackend``  - real BFV encryption (Pyfhel 3.5 on Microsoft SEAL).
* ``PlainBackend``   - NOT ENCRYPTED. Python integers with the same slot
  layout, rotations, depth limit and plaintext modulus. Use it to check the
  logic of the tools before Pyfhel is built.

Choose with the environment variable ``FHE_BACKEND`` (``pyfhel`` or ``plain``).

BFV arithmetic is exact modulo the plaintext modulus t. Results are decoded
into the signed range (-t/2, t/2); anything outside would wrap around
silently. The tools prevent that by tracking an upper bound for every value
and refusing operations whose result could leave the range.

Each multiplication consumes noise budget. Pyfhel/SEAL does not bootstrap, so
the number of multiplications is limited to ``depth``. The counter is kept in
Python and stored next to every serialised ciphertext, because Pyfhel keeps
its own counter only in memory.
"""

from __future__ import annotations

import io
import json
import os
import struct
from typing import Any

import numpy as np

# Default parameters: 8192 slots per row, 50-bit plaintext modulus, four
# multiplications deep. With n = 16384, four multiplications of any kind leave
# a comfortable noise margin at t_bits = 50 (checked in selftest).
DEFAULT_N = 2**14
DEFAULT_T_BITS = 50
DEFAULT_DEPTH = 4


class DepthExceeded(RuntimeError):
    """Raised when a computation needs more multiplications than the budget allows."""


def backend_name() -> str:
    return os.environ.get("FHE_BACKEND", "pyfhel").lower()


def sum_rotation_steps(rows: int) -> list[int]:
    """Rotations a log-depth sum over ``rows`` slots needs: 1, 2, 4, ... below rows."""
    steps, k = [], 1
    while k < rows:
        steps.append(k)
        k *= 2
    return steps


def create_owner(rows: int, n: int = DEFAULT_N, t_bits: int = DEFAULT_T_BITS,
                 depth: int = DEFAULT_DEPTH):
    """Create a key-holding backend (data owner side) for a table of ``rows`` rows."""
    if backend_name() == "plain":
        return PlainBackend.create(n=n, t_bits=t_bits, depth=depth, rows=rows)
    return PyfhelBackend.create(n=n, t_bits=t_bits, depth=depth, rows=rows)


def from_public(bundle: dict[str, bytes]):
    """Create a compute-only backend (server side) from public material."""
    meta = json.loads(bundle["meta"].decode())
    if meta["backend"] == "plain":
        return PlainBackend.from_public(bundle)
    return PyfhelBackend.from_public(bundle)


def _int_vector(vec, slots: int) -> np.ndarray:
    vec = np.asarray(vec).ravel()
    if vec.size > slots:
        raise ValueError(f"vector of {vec.size} values exceeds {slots} slots")
    out = np.zeros(slots, dtype=np.int64)
    for i, v in enumerate(vec):
        iv = int(v)
        if iv != v:
            raise ValueError(f"BFV encodes integers only, got {v!r}")
        out[i] = iv
    return out


# --------------------------------------------------------------------------- #
#  Real encryption: Pyfhel / SEAL BFV
# --------------------------------------------------------------------------- #
class PyfhelBackend:
    """BFV through Pyfhel: exact integer arithmetic on encrypted vectors."""

    name = "pyfhel-bfv (exact integers)"

    def __init__(self, he, meta: dict[str, Any], has_secret: bool):
        self.he = he
        self.meta = meta
        self.depth = meta["depth"]
        self.slots = meta["slots"]
        self.t = meta["t"]
        self.has_secret = has_secret

    # -- key generation and public export ------------------------------------
    @classmethod
    def create(cls, n: int, t_bits: int, depth: int, rows: int) -> "PyfhelBackend":
        from Pyfhel import Pyfhel

        he = Pyfhel()
        he.contextGen(scheme="bfv", n=n, t_bits=t_bits, sec=128)
        he.keyGen()
        he.relinKeyGen()
        # Only the steps a sum over the table needs. Keys for every power of two
        # up to n/2 would be about four times larger.
        steps = sum_rotation_steps(rows)
        he.rotateKeyGen(steps)
        meta = {"backend": "pyfhel-bfv", "n": n, "slots": n // 2,
                "t": int(he.t), "depth": depth, "rotation_steps": steps}
        return cls(he, meta, has_secret=True)

    def export_public(self) -> dict[str, bytes]:
        """Everything a server needs to compute. No secret key."""
        return {
            "meta": json.dumps(self.meta).encode(),
            "context": self.he.to_bytes_context(),
            "public_key": self.he.to_bytes_public_key(),
            "relin_key": self.he.to_bytes_relin_key(),
            "rotate_key": self.he.to_bytes_rotate_key(),
        }

    def export_secret(self) -> bytes:
        return self.he.to_bytes_secret_key()

    def import_secret(self, data: bytes) -> None:
        self.he.from_bytes_secret_key(data)
        self.has_secret = True

    @classmethod
    def from_public(cls, bundle: dict[str, bytes]) -> "PyfhelBackend":
        from Pyfhel import Pyfhel

        meta = json.loads(bundle["meta"].decode())
        he = Pyfhel()
        he.from_bytes_context(bundle["context"])
        he.from_bytes_public_key(bundle["public_key"])
        he.from_bytes_relin_key(bundle["relin_key"])
        he.from_bytes_rotate_key(bundle["rotate_key"])
        return cls(he, meta, has_secret=False)

    def secret_key_present(self) -> bool:
        return not self.he.is_secret_key_empty()

    # -- helpers --------------------------------------------------------------
    def _check_budget(self, *cts) -> int:
        lvl = max(c.mod_level for c in cts)
        if lvl >= self.depth:
            raise DepthExceeded(f"no multiplications left (used {lvl} of {self.depth})")
        return lvl + 1

    def _encode(self, vec):
        return self.he.encodeInt(_int_vector(vec, self.slots))

    # -- owner operations -----------------------------------------------------
    def encrypt(self, vec):
        return self.he.encryptInt(_int_vector(vec, self.slots))

    def decrypt(self, ct) -> np.ndarray:
        """Signed integers in (-t/2, t/2)."""
        if not self.secret_key_present():
            raise PermissionError("this backend holds no secret key")
        return np.asarray(self.he.decryptInt(ct), dtype=np.int64)

    def noise_budget(self, ct) -> int:
        """Remaining noise budget in bits (needs the secret key)."""
        return int(self.he.noise_level(ct))

    # -- homomorphic operations (compute side) -------------------------------
    def add(self, a, b):
        out = self.he.add(a, b, in_new_ctxt=True)
        out.mod_level = max(a.mod_level, b.mod_level)
        return out

    def sub(self, a, b):
        out = self.he.sub(a, b, in_new_ctxt=True)
        out.mod_level = max(a.mod_level, b.mod_level)
        return out

    def add_plain(self, ct, vec):
        out = self.he.add_plain(ct, self._encode(vec), in_new_ctxt=True)
        out.mod_level = ct.mod_level
        return out

    def mul_plain(self, ct, vec):
        lvl = self._check_budget(ct)
        out = self.he.multiply_plain(ct, self._encode(vec), in_new_ctxt=True)
        out.mod_level = lvl
        return out

    def mul_const(self, ct, c: int):
        """Multiply every slot by one integer constant (counts as a multiplication)."""
        return self.mul_plain(ct, np.full(self.slots, int(c), dtype=np.int64))

    def mul(self, a, b):
        lvl = self._check_budget(a, b)
        out = self.he.multiply(a, b, in_new_ctxt=True)
        self.he.relinearize(out)
        out.mod_level = lvl
        return out

    def rotate(self, ct, k: int):
        """Rotate left by k slots within the first row (k < 0 rotates right)."""
        out = self.he.rotate(ct, int(k), in_new_ctxt=True)
        out.mod_level = ct.mod_level
        return out

    def level(self, ct) -> int:
        return int(ct.mod_level)

    # -- serialisation --------------------------------------------------------
    def ct_to_bytes(self, ct) -> bytes:
        return struct.pack("<B", ct.mod_level) + ct.to_bytes("zstd")

    def ct_from_bytes(self, data: bytes):
        from Pyfhel import PyCtxt

        level = struct.unpack("<B", data[:1])[0]
        ct = PyCtxt(pyfhel=self.he, bytestring=data[1:])
        ct.mod_level = level
        return ct


# --------------------------------------------------------------------------- #
#  No encryption: Python integers with the same interface
# --------------------------------------------------------------------------- #
class _PlainCt:
    __slots__ = ("v", "level")

    def __init__(self, v: list[int], level: int = 0):
        self.v = v
        self.level = level


class PlainBackend:
    """NOT ENCRYPTED. Same slots, rotations, depth limit and modulus as BFV."""

    name = "plain-integers (NOT ENCRYPTED)"
    # A 50-bit prime of the same kind BFV uses (t = 1 mod 2n), so range
    # refusals behave identically.
    T = 1125899904679937

    def __init__(self, meta: dict[str, Any], has_secret: bool):
        self.meta = meta
        self.slots = meta["slots"]
        self.depth = meta["depth"]
        self.t = meta["t"]
        self.has_secret = has_secret

    @classmethod
    def create(cls, n: int, t_bits: int, depth: int, rows: int) -> "PlainBackend":
        meta = {"backend": "plain", "n": n, "slots": n // 2, "t": cls.T, "depth": depth,
                "rotation_steps": sum_rotation_steps(rows)}
        return cls(meta, has_secret=True)

    def export_public(self) -> dict[str, bytes]:
        return {"meta": json.dumps(self.meta).encode()}

    def export_secret(self) -> bytes:
        return b"plain"

    def import_secret(self, data: bytes) -> None:
        self.has_secret = True

    @classmethod
    def from_public(cls, bundle: dict[str, bytes]) -> "PlainBackend":
        return cls(json.loads(bundle["meta"].decode()), has_secret=False)

    def secret_key_present(self) -> bool:
        return self.has_secret

    def _vec(self, vec) -> list[int]:
        return [int(x) for x in _int_vector(vec, self.slots)]

    def _wrap(self, v: list[int]) -> list[int]:
        """Reduce into the signed range (-t/2, t/2), exactly like BFV decoding."""
        t, h = self.t, self.t // 2
        return [((x + h) % t) - h for x in v]

    def _mult_level(self, *cts) -> int:
        lvl = max(c.level for c in cts)
        if lvl >= self.depth:
            raise DepthExceeded(f"no multiplications left (used {lvl} of {self.depth})")
        return lvl + 1

    def encrypt(self, vec):
        return _PlainCt(self._vec(vec))

    def decrypt(self, ct) -> np.ndarray:
        if not self.has_secret:
            raise PermissionError("this backend holds no secret key")
        return np.array(self._wrap(ct.v), dtype=np.int64)

    def noise_budget(self, ct) -> int:
        return 999

    def add(self, a, b):
        return _PlainCt(self._wrap([x + y for x, y in zip(a.v, b.v)]), max(a.level, b.level))

    def sub(self, a, b):
        return _PlainCt(self._wrap([x - y for x, y in zip(a.v, b.v)]), max(a.level, b.level))

    def add_plain(self, ct, vec):
        return _PlainCt(self._wrap([x + y for x, y in zip(ct.v, self._vec(vec))]), ct.level)

    def mul_plain(self, ct, vec):
        lvl = self._mult_level(ct)
        return _PlainCt(self._wrap([x * y for x, y in zip(ct.v, self._vec(vec))]), lvl)

    def mul_const(self, ct, c: int):
        return self.mul_plain(ct, np.full(self.slots, int(c), dtype=np.int64))

    def mul(self, a, b):
        lvl = self._mult_level(a, b)
        return _PlainCt(self._wrap([x * y for x, y in zip(a.v, b.v)]), lvl)

    def rotate(self, ct, k: int):
        if int(k) not in self.meta["rotation_steps"]:
            raise ValueError(f"no rotation key for step {k}")
        k = int(k) % self.slots
        return _PlainCt(ct.v[k:] + ct.v[:k], ct.level)

    def level(self, ct) -> int:
        return ct.level

    def ct_to_bytes(self, ct) -> bytes:
        return struct.pack("<B", ct.level) + json.dumps(ct.v).encode()

    def ct_from_bytes(self, data: bytes):
        level = struct.unpack("<B", data[:1])[0]
        return _PlainCt(json.loads(data[1:].decode()), level)


# --------------------------------------------------------------------------- #
#  Bundles on the wire (JSON with base64 fields)
# --------------------------------------------------------------------------- #
def bundle_to_json(bundle: dict[str, bytes]) -> dict[str, str]:
    import base64

    return {k: base64.b64encode(v).decode() for k, v in bundle.items()}


def bundle_from_json(data: dict[str, str]) -> dict[str, bytes]:
    import base64

    return {k: base64.b64decode(v) for k, v in data.items()}
