"""Where things live, and who may read what.

    store/          everything the compute side may see (safe to put on the server)
      public/       context, public key, relinearisation and rotation keys
      plain.json    plaintext columns (employee_id, department) and the row count
      columns/      one ciphertext per encrypted column
      handles/      results of tool calls: ciphertext + JSON recipe
      reveal_requests.jsonl
    owner_keys/     the secret key. Never on the compute side. Never in Git.

Both locations can be moved with BLIND_STORE and BLIND_KEYS.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import backend as fhe

ROOT = Path(__file__).resolve().parent.parent
STORE = Path(os.environ.get("BLIND_STORE", ROOT / "store"))
KEYS = Path(os.environ.get("BLIND_KEYS", ROOT / "owner_keys"))
DATA = ROOT / "data" / "employees.csv"

PUBLIC_PARTS = ["meta", "context", "public_key", "relin_key", "rotate_key"]


def save_public(bundle: dict[str, bytes]) -> None:
    (STORE / "public").mkdir(parents=True, exist_ok=True)
    for k, v in bundle.items():
        (STORE / "public" / f"{k}.bin").write_bytes(v)


def load_public() -> dict[str, bytes]:
    out = {}
    for k in PUBLIC_PARTS:
        p = STORE / "public" / f"{k}.bin"
        if p.exists():
            out[k] = p.read_bytes()
    return out


def compute_backend():
    """The server's view: public material only."""
    be = fhe.from_public(load_public())
    if be.secret_key_present():
        raise RuntimeError("compute side must not hold a secret key")
    return be


def owner_backend():
    """The data owner's view: public material plus the secret key."""
    be = fhe.from_public(load_public())
    be.import_secret((KEYS / "secret.bin").read_bytes())
    return be


def load_plain() -> dict:
    return json.loads((STORE / "plain.json").read_text())
