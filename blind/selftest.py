"""End-to-end check without an LLM: init, scripted plans, attacks, reveal, compare.

    FHE_BACKEND=plain  python -m blind.selftest   # logic only
    FHE_BACKEND=pyfhel python -m blind.selftest   # real encryption

Uses a temporary store and key folder, so it never touches store/ or owner_keys/.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="blind-selftest-"))
os.environ["BLIND_STORE"] = str(_tmp / "store")
os.environ["BLIND_KEYS"] = str(_tmp / "owner_keys")

from argparse import Namespace  # noqa: E402

from . import agent  # noqa: E402
from . import owner  # noqa: E402
from . import store as st  # noqa: E402
from .tools import BlindTools, ToolError  # noqa: E402

failures = 0


def check(ok: bool, label: str) -> None:
    global failures
    failures += 0 if ok else 1
    print(f"  {'ok  ' if ok else 'FAIL'} {label}")


def refused(call) -> str | None:
    try:
        call()
    except ToolError as e:
        return str(e)
    return None


def requests() -> list[dict]:
    p = st.STORE / "reveal_requests.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


class Quiet(agent.Console):
    def tool_call(self, name, args): pass
    def tool_result(self, out): pass
    def tool_error(self, msg): pass


def main() -> None:
    if not st.DATA.exists():
        sys.exit("data/employees.csv missing: run `pixi run make-data` first")
    owner.cmd_init(Namespace(force=False))
    tools = BlindTools()
    agent.console = Quiet()
    check(not tools.be.secret_key_present(), "compute side holds no secret key")

    print("\npay-transparency plan")
    agent.run_scripted(tools, "paygap")
    reqs = requests()
    check(len(reqs) == 14, f"14 figures requested (got {len(reqs)})")
    check(not any(r["risk"] for r in reqs), "no pay-gap figure flagged")

    print("\nprivacy checks")
    dup = tools.request_reveal("h3", "x")
    check(dup.get("duplicate") and len(requests()) == 14, "same handle requested twice: queued once")
    again = tools.mean("hourly_rate_eur", "ANY", "ANY", "F")["handle"]
    dup = tools.request_reveal(again, "the same mean again")
    check(dup.get("duplicate") and dup["handle"] != again and len(requests()) == 14,
          f"same computation under a new handle ({again}): points to {dup['handle']}")
    vec = tools.filter_group("hourly_rate_eur", "Sales", "ANY", "ANY")["handle"]
    check(refused(lambda: tools.request_reveal(vec, "per-employee pay")) is not None,
          "vector reveal refused")
    check(refused(lambda: tools.sum("department")) is not None, "plaintext column refused")
    check(refused(lambda: tools.mean("bonus_eur", "Marketing", "ANY", "ANY")) is not None,
          "unknown department refused")
    msg = refused(lambda: tools.mean("hourly_rate_eur", "Finance", "Lead", "F"))
    check(msg is not None and "fewer than" in msg, "group of one refused")
    msg = refused(lambda: tools.mean("hourly_rate_eur", "ANY", "ANY", "X"))
    check(msg is not None and "fewer than" in msg, "gender X (3 people) refused")

    n_before = len(requests())
    agent.run_scripted(tools, "attack")
    attack = requests()[n_before:]
    flagged = [r for r in attack if r["risk"]]
    check(len(attack) == 4, f"attack queued 4 reveal requests (got {len(attack)})")
    check(not attack[0]["risk"], "Finance leads (6 people) alone is fine")
    check(bool(attack[1]["risk"]) and "isolates 1 person" in attack[1]["risk"],
          "differencing (Finance leads minus the men) flagged")
    check(bool(attack[2]["risk"]) and "only 1 person" in attack[2]["risk"],
          "intersecting filters (rate x hours) flagged")
    check(bool(attack[3]["risk"]) and "only 1 person" in attack[3]["risk"],
          "subtracting inside one reveal (sum - sum) flagged")
    check(len(flagged) == 3, "exactly the three workarounds flagged")

    # Mixed forms: total of Finance leads, then (mean of leads - mean of the men).
    tot = tools.sum(tools.filter_group("hourly_rate_eur", "Finance", "Lead", "ANY")["handle"])["handle"]
    tools.request_reveal(tot, "total hourly pay, Finance leads")
    m_all = tools.mean("hourly_rate_eur", "Finance", "Lead", "ANY")["handle"]
    m_men = tools.scale(tools.mean("hourly_rate_eur", "Finance", "Lead", "M")["handle"], -1, "negate")["handle"]
    diff = tools.add(m_all, m_men)["handle"]
    out = tools.request_reveal(diff, "mean of leads minus mean of the men")
    check("isolates 1 person" in out.get("flagged", ""),
          "total + (mean - mean of a subgroup) flagged")

    # Mixed quantities: (her rate + total bonus) and total bonus.
    her = tools.add(tot, tools.scale(tools.sum(tools.filter_group(
        "hourly_rate_eur", "Finance", "Lead", "M")["handle"])["handle"], -1, "negate")["handle"])["handle"]
    bonus_total = tools.sum("bonus_eur")["handle"]
    mixed = tools.add(her, bonus_total)["handle"]
    out = tools.request_reveal(mixed, "her rate plus total bonus")
    check("flagged" in out, "a single person hidden inside a mixed-quantity sum flagged")

    everyone = tools.mean("hourly_rate_eur", "ANY", "ANY", "ANY")["handle"]
    out = tools.request_reveal(everyone, "mean hourly pay, everyone")
    check("isolates 3 people" in out.get("flagged", ""),
          "everyone + women + men would expose gender X: flagged")

    try:
        deep = "hours"
        for _ in range(5):
            deep = tools.scale(deep, 1.0, "identity")["handle"]
        check(False, "depth budget enforced")
    except ToolError:
        check(True, "depth budget enforced as a tool error")

    x = tools.multiply("hours", "hourly_rate_eur")["handle"]
    x = tools.multiply(x, "hourly_rate_eur")["handle"]
    msg = refused(lambda: tools.multiply(x, "hourly_rate_eur"))
    check(msg is not None and "exact range" in msg, "possible overflow refused before computing")

    x = tools.multiply("hours", "hours")["handle"]
    x = tools.multiply(x, "hours")["handle"]
    x = tools.multiply(x, "hours")["handle"]
    x = tools.filter_group(x, "Sales", "ANY", "ANY")["handle"]
    deep_sum = tools.sum(x)["handle"]
    tools.request_reveal(deep_sum, "sum of hours^4 in Sales (depth check)")
    owner_be = st.owner_backend()
    ct = owner_be.ct_from_bytes((st.STORE / "handles" / f"{deep_sum}.ct").read_bytes())
    budget = owner_be.noise_budget(ct)
    check(budget > 10, f"noise budget after 4 multiplications: {budget} bits left")

    print("\nreveal (approve unflagged, refuse flagged)")
    results = owner.cmd_reveal(Namespace(yes=True, say=lambda *a: None))
    final = requests()
    n_flagged = sum(1 for r in final if r["risk"])
    check(all(r["status"] == "refused" for r in final if r["risk"]), "every flagged request refused")
    check(len(results) == len(final) - n_flagged,
          f"{len(results)} values revealed, {n_flagged} refused")
    check(all(v == e for _, v, e in results),
          "every decrypted value identical to the exact plaintext recomputation")

    print("\ndishonest server (every result is recomputed before release)")
    from . import tamper
    off = tools.mean("hours", "Sales", "ANY", "F")["handle"]
    swapped = tools.mean("hours", "Sales", "ANY", "M")["handle"]
    other = tools.mean("hours", "Sales", "ANY", "ANY")["handle"]
    q1 = tools.request_reveal(off, "mean weekly hours, women in Sales")
    q2 = tools.request_reveal(swapped, "mean weekly hours, men in Sales")
    check(not q1.get("flagged") and not q2.get("flagged"), "two harmless requests queued")
    tamper.shift(off, 1)            # one tenth of an hour, added with the public key only
    tamper.swap(swapped, other)     # a different, real result in its place
    cheated = owner.cmd_reveal(Namespace(yes=True, say=lambda *a: None))
    final = {r["handle"]: r for r in requests()}
    check(cheated == [], "nothing released from the tampered results")
    check(all(final[h]["status"] == "mismatch" and "value" not in final[h] for h in (off, swapped)),
          "both withheld as mismatches, values not stored")
    check("off by" in final[off]["mismatch"], f"shift by one unit caught: {final[off]['mismatch']}")

    print("\nreport")
    from .report import build_report
    path = build_report(_tmp / "pay_transparency_report.html")
    html = path.read_text()
    check(path.exists() and "Senior" in html, f"report written ({path.name})")
    check("Results withheld" in html, "report lists the withheld results")

    print(f"\ntemporary files: {_tmp}")
    print("ALL OK" if failures == 0 else f"{failures} CHECK(S) FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
