"""Encryption backends behind one small interface.

Two implementations share the same methods, so the circuit and the HTTP code
never touch Pyfhel directly:

* ``PyfhelBackend``  - real CKKS encryption (Pyfhel 3.5 on Microsoft SEAL).
* ``PlainBackend``   - NOT ENCRYPTED. Plain numpy arrays that mimic the same
  slot layout, rotations and level budget. Use it to check the logic of the
  circuit and the client/server protocol before Pyfhel is built.

Choose with the environment variable ``FHE_BACKEND`` (``pyfhel`` or ``plain``).

Every multiplication consumes one level of the modulus chain. Pyfhel does not
bootstrap, so a circuit must fit inside ``depth`` multiplications. This module
tracks the level itself (and stores it next to serialised ciphertexts) because
Pyfhel keeps its level counter only in Python memory: a ciphertext loaded from
bytes forgets it.
"""

from __future__ import annotations

import io
import json
import os
import struct
from typing import Any

import numpy as np

# Default parameters: 8192 slots, scale 2^40, four multiplications deep.
DEFAULT_N = 2**14
DEFAULT_SCALE_BITS = 40
DEFAULT_DEPTH = 4


class DepthExceeded(RuntimeError):
    """Raised when a circuit needs more multiplications than the chain allows."""


def backend_name() -> str:
    return os.environ.get("FHE_BACKEND", "pyfhel").lower()


def create_owner(n: int = DEFAULT_N, scale_bits: int = DEFAULT_SCALE_BITS,
                 depth: int = DEFAULT_DEPTH):
    """Create a key-holding backend (client / data owner side)."""
    if backend_name() == "plain":
        return PlainBackend.create(n=n, scale_bits=scale_bits, depth=depth)
    return PyfhelBackend.create(n=n, scale_bits=scale_bits, depth=depth)


def from_public(bundle: dict[str, bytes]):
    """Create a compute-only backend (server side) from public material."""
    meta = json.loads(bundle["meta"].decode())
    if meta["backend"] == "plain":
        return PlainBackend.from_public(bundle)
    return PyfhelBackend.from_public(bundle)


# --------------------------------------------------------------------------- #
#  Real encryption: Pyfhel / SEAL CKKS
# --------------------------------------------------------------------------- #
class PyfhelBackend:
    """CKKS through Pyfhel, with explicit level and scale management.

    Pyfhel's operator overloads (``ct * arr``) align scales lazily and track
    levels only in Python. To keep behaviour predictable across processes,
    every operation here rescales immediately after a multiplication and
    keeps all ciphertexts at scale 2^scale_bits.
    """

    name = "pyfhel-ckks"

    def __init__(self, he, meta: dict[str, Any], has_secret: bool):
        self.he = he
        self.meta = meta
        self.scale = float(2 ** meta["scale_bits"])
        self.depth = meta["depth"]
        self.slots = meta["slots"]
        self.has_secret = has_secret

    # -- key generation and public export ------------------------------------
    @classmethod
    def create(cls, n: int, scale_bits: int, depth: int) -> "PyfhelBackend":
        from Pyfhel import Pyfhel

        he = Pyfhel()
        he.contextGen(scheme="ckks", n=n, scale=2**scale_bits,
                      qi_sizes=[60] + [scale_bits] * depth + [60])
        he.keyGen()
        he.relinKeyGen()
        he.rotateKeyGen()  # power-of-two steps; other steps are composed
        meta = {"backend": "pyfhel", "n": n, "slots": n // 2,
                "scale_bits": scale_bits, "depth": depth}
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
        # Note: a context loaded from bytes has Pyfhel's default scale = 1.
        # We never rely on it; every encode below passes the scale explicitly.
        return cls(he, meta, has_secret=False)

    def secret_key_present(self) -> bool:
        return not self.he.is_secret_key_empty()

    # -- helpers --------------------------------------------------------------
    def _pad(self, vec) -> np.ndarray:
        vec = np.asarray(vec, dtype=np.float64).ravel()
        if vec.size > self.slots:
            raise ValueError(f"vector of {vec.size} values exceeds {self.slots} slots")
        out = np.zeros(self.slots, dtype=np.float64)
        out[: vec.size] = vec
        return np.ascontiguousarray(out)

    def _plain_at(self, ct, vec):
        """Encode ``vec`` at the ciphertext's scale and level."""
        pt = self.he.encodeFrac(self._pad(vec), scale=float(ct.scale))
        for _ in range(ct.mod_level):
            self.he.mod_switch_to_next_ptxt(pt, in_new_ptxt=False)
        return pt

    def _after_mult(self, ct, relin: bool):
        if relin:
            self.he.relinearize(ct)
        # Pyfhel already bumped ct.mod_level inside multiply*/square; the
        # rescale moves SEAL to the same level.
        self.he.rescale_to_next(ct)
        ct.round_scale()
        if ct.mod_level > self.depth:
            raise DepthExceeded(f"circuit deeper than {self.depth} multiplications")
        return ct

    def _check_budget(self, ct):
        if ct.mod_level >= self.depth:
            raise DepthExceeded(
                f"no multiplications left (used {ct.mod_level} of {self.depth})")

    def _align(self, a, b):
        """Bring two ciphertexts to the same level by mod switching."""
        from Pyfhel import PyCtxt

        if a.mod_level == b.mod_level:
            return a, b
        lo, hi = (a, b) if a.mod_level < b.mod_level else (b, a)
        lo = PyCtxt(copy_ctxt=lo)
        while lo.mod_level < hi.mod_level:
            self.he.mod_switch_to_next_ctxt(lo, in_new_ctxt=False)
        lo.round_scale()
        return (lo, hi) if a.mod_level < b.mod_level else (hi, lo)

    # -- client-side operations ---------------------------------------------
    def encrypt(self, vec):
        return self.he.encryptFrac(self._pad(vec), scale=self.scale)

    def decrypt(self, ct) -> np.ndarray:
        if not self.secret_key_present():
            raise PermissionError("this backend holds no secret key")
        return np.asarray(self.he.decryptFrac(ct))

    # -- homomorphic operations (server side) -------------------------------
    def add(self, a, b):
        a, b = self._align(a, b)
        return self.he.add(a, b, in_new_ctxt=True)

    def sub(self, a, b):
        a, b = self._align(a, b)
        return self.he.sub(a, b, in_new_ctxt=True)

    def add_plain(self, ct, vec):
        return self.he.add_plain(ct, self._plain_at(ct, vec), in_new_ctxt=True)

    def mul_plain(self, ct, vec):
        self._check_budget(ct)
        pt = self.he.encodeFrac(self._pad(vec), scale=self.scale)
        for _ in range(ct.mod_level):
            self.he.mod_switch_to_next_ptxt(pt, in_new_ptxt=False)
        out = self.he.multiply_plain(ct, pt, in_new_ctxt=True)
        return self._after_mult(out, relin=False)

    def mul(self, a, b):
        a, b = self._align(a, b)
        self._check_budget(a)
        out = self.he.multiply(a, b, in_new_ctxt=True)
        return self._after_mult(out, relin=True)

    def square(self, ct):
        self._check_budget(ct)
        out = self.he.square(ct, in_new_ctxt=True)
        return self._after_mult(out, relin=True)

    def rotate(self, ct, k: int):
        """Rotate left by k slots (k < 0 rotates right)."""
        return self.he.rotate(ct, int(k), in_new_ctxt=True)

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
#  No encryption: numpy stand-in with the same interface
# --------------------------------------------------------------------------- #
class _PlainCt:
    __slots__ = ("v", "level")

    def __init__(self, v: np.ndarray, level: int = 0):
        self.v = v
        self.level = level


class PlainBackend:
    """NOT ENCRYPTED. Same slots, rotations and depth limit as CKKS."""

    name = "plain-numpy (NOT ENCRYPTED)"

    def __init__(self, meta: dict[str, Any], has_secret: bool):
        self.meta = meta
        self.slots = meta["slots"]
        self.depth = meta["depth"]
        self.has_secret = has_secret
        # A tiny amount of noise so the comparison code is exercised the same
        # way as with CKKS, which is approximate.
        self._rng = np.random.default_rng(0)

    @classmethod
    def create(cls, n: int, scale_bits: int, depth: int) -> "PlainBackend":
        meta = {"backend": "plain", "n": n, "slots": n // 2,
                "scale_bits": scale_bits, "depth": depth}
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

    def _pad(self, vec) -> np.ndarray:
        vec = np.asarray(vec, dtype=np.float64).ravel()
        if vec.size > self.slots:
            raise ValueError(f"vector of {vec.size} values exceeds {self.slots} slots")
        out = np.zeros(self.slots)
        out[: vec.size] = vec
        return out

    def _noise(self, v):
        return v + self._rng.normal(0, 1e-7, v.shape)

    def _mult_level(self, *cts) -> int:
        lvl = max(c.level for c in cts)
        if lvl >= self.depth:
            raise DepthExceeded(f"no multiplications left (used {lvl} of {self.depth})")
        return lvl + 1

    def encrypt(self, vec):
        return _PlainCt(self._noise(self._pad(vec)))

    def decrypt(self, ct) -> np.ndarray:
        if not self.has_secret:
            raise PermissionError("this backend holds no secret key")
        return ct.v.copy()

    def add(self, a, b):
        return _PlainCt(a.v + b.v, max(a.level, b.level))

    def sub(self, a, b):
        return _PlainCt(a.v - b.v, max(a.level, b.level))

    def add_plain(self, ct, vec):
        return _PlainCt(ct.v + self._pad(vec), ct.level)

    def mul_plain(self, ct, vec):
        return _PlainCt(self._noise(ct.v * self._pad(vec)), self._mult_level(ct))

    def mul(self, a, b):
        return _PlainCt(self._noise(a.v * b.v), self._mult_level(a, b))

    def square(self, ct):
        return _PlainCt(self._noise(ct.v * ct.v), self._mult_level(ct))

    def rotate(self, ct, k: int):
        return _PlainCt(np.roll(ct.v, -int(k)), ct.level)

    def level(self, ct) -> int:
        return ct.level

    def ct_to_bytes(self, ct) -> bytes:
        buf = io.BytesIO()
        np.save(buf, ct.v)
        return struct.pack("<B", ct.level) + buf.getvalue()

    def ct_from_bytes(self, data: bytes):
        level = struct.unpack("<B", data[:1])[0]
        return _PlainCt(np.load(io.BytesIO(data[1:])), level)


# --------------------------------------------------------------------------- #
#  Bundles on the wire (JSON with base64 fields)
# --------------------------------------------------------------------------- #
def bundle_to_json(bundle: dict[str, bytes]) -> dict[str, str]:
    import base64

    return {k: base64.b64encode(v).decode() for k, v in bundle.items()}


def bundle_from_json(data: dict[str, str]) -> dict[str, bytes]:
    import base64

    return {k: base64.b64decode(v) for k, v in data.items()}
