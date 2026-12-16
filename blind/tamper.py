"""What a dishonest server could do, for tests and the browser demo.

The server holds every ciphertext and the public key, so it can replace a
stored result with anything it can compute: another result, or the right
result shifted by a little. It cannot read either. HR catches both, because
every result is recomputed from the original data before it is released
(``owner._open``).
"""

from __future__ import annotations

import shutil

from . import store as st


def shift(handle: str, units: int = 1) -> None:
    """Add ``units`` (in the result's internal unit, e.g. one cent) to a stored result.

    Uses the public key only, like a real server would.
    """
    be = st.compute_backend()
    path = st.STORE / "handles" / f"{handle}.ct"
    ct = be.ct_from_bytes(path.read_bytes())
    path.write_bytes(be.ct_to_bytes(be.add_plain(ct, [units])))


def swap(handle: str, other: str) -> None:
    """Replace a stored result with the ciphertext of another one."""
    d = st.STORE / "handles"
    shutil.copyfile(d / f"{other}.ct", d / f"{handle}.ct")
