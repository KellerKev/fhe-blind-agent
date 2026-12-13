"""End-to-end check without an LLM: init, scripted plan, reveal, compare.

    FHE_BACKEND=plain  python -m blind.selftest   # logic only
    FHE_BACKEND=pyfhel python -m blind.selftest   # real encryption

Uses a temporary store and key folder, so it never touches store/ or owner_keys/.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="blind-selftest-"))
os.environ["BLIND_STORE"] = str(_tmp / "store")
os.environ["BLIND_KEYS"] = str(_tmp / "owner_keys")

from argparse import Namespace  # noqa: E402

from . import owner  # noqa: E402
from . import store as st  # noqa: E402
from .agent import run_scripted  # noqa: E402
from .tools import BlindTools, ToolError  # noqa: E402


def main() -> None:
    if not st.DATA.exists():
        sys.exit("data/employees.csv missing: run `pixi run make-data` first")
    owner.cmd_init(Namespace(force=False))
    tools = BlindTools()
    assert not tools.be.secret_key_present(), "compute side holds a secret key"
    run_scripted(tools)

    failures = 0
    print("\npolicy checks")
    for label, call in [
        ("vector reveal refused", lambda: tools.request_reveal("h2", "per-employee pay")),
        ("plaintext column refused", lambda: tools.sum("department")),
        ("unknown department refused", lambda: tools.mean("bonus_eur", "Marketing")),
    ]:
        try:
            call()
            print(f"  FAIL {label}")
            failures += 1
        except ToolError:
            print(f"  ok   {label}")

    try:
        deep = "hours"
        for _ in range(5):
            deep = tools.scale(deep, 1.0, "identity")["handle"]
        print("  FAIL depth budget not enforced")
        failures += 1
    except ToolError:
        print("  ok   depth budget enforced as a tool error")

    print("\nreveal")
    results = owner.cmd_reveal(Namespace(yes=True))
    for handle, value, expected in results:
        rel = abs(value - expected) / max(1.0, abs(expected))
        ok = rel < 1e-4
        failures += 0 if ok else 1
        print(f"  {'ok  ' if ok else 'FAIL'} {handle}: relative error {rel:.1e}")
    if len(results) != 2:
        print(f"  FAIL expected 2 revealed values, got {len(results)}")
        failures += 1

    print(f"\ntemporary files: {_tmp}")
    print("ALL OK" if failures == 0 else f"{failures} CHECK(S) FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
