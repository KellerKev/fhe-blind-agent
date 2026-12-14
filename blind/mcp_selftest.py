"""Drive the MCP server the way Claude Code or Codex would: over stdio, as a subprocess.

    python -m blind.mcp_selftest

Uses a temporary store and key folder (plain or Pyfhel backend, per FHE_BACKEND).
Checks that the 8 tools and 3 prompts are listed, that a mean can be built and
queued, that results carry handles and never values, that a small group is
refused and that a differencing attack is flagged.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from argparse import Namespace
from pathlib import Path

import anyio

_tmp = Path(tempfile.mkdtemp(prefix="blind-mcp-"))
os.environ["BLIND_STORE"] = str(_tmp / "store")
os.environ["BLIND_KEYS"] = str(_tmp / "owner_keys")

from mcp import Client, StdioServerParameters  # noqa: E402

from . import owner  # noqa: E402
from . import store as st  # noqa: E402

failures = 0


def check(ok: bool, label: str) -> None:
    global failures
    failures += 0 if ok else 1
    print(f"  {'ok  ' if ok else 'FAIL'} {label}")


async def run() -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "blind.mcp_server"],
                                   env=dict(os.environ), cwd=str(st.ROOT))
    async with Client(params) as c:
        tools = (await c.list_tools()).tools
        check(len(tools) == 8 and {t.name for t in tools} >= {"mean", "request_reveal"},
              f"8 tools listed ({', '.join(t.name for t in tools)})")
        prompts = (await c.list_prompts()).prompts
        check({p.name for p in prompts} == {"pay_transparency", "privacy_attack", "labour_cost"},
              "3 prompts listed")
        p = await c.get_prompt("pay_transparency", {})
        check("Pay Transparency" in p.messages[0].content.text, "prompt text served")

        async def call(name, **args):
            r = await c.call_tool(name, args)
            text = r.content[0].text
            return r.is_error, (text if r.is_error else json.loads(text))

        err, d = await call("describe_dataset")
        check(not err and d.get("rows") == 200, "describe_dataset over MCP")

        err, m = await call("mean", source="hourly_rate_eur", department="ANY",
                            job_level="Senior", gender="F")
        check(not err and m["handle"].startswith("h") and "value" not in m,
              f"mean returns a handle, no value ({m.get('handle')})")
        err, q = await call("request_reveal", handle=m["handle"], label="mean hourly pay, women, Senior")
        check(not err and q["queued"] and "flagged" not in q, "reveal queued, not flagged")

        err, msg = await call("mean", source="hourly_rate_eur", department="Finance",
                              job_level="Lead", gender="F")
        check(err and "fewer than" in msg, "group of one refused")

        _, a = await call("mean", source="hourly_rate_eur", department="Finance", job_level="Lead",
                          gender="ANY")
        _, b = await call("mean", source="hourly_rate_eur", department="Finance", job_level="Lead",
                          gender="M")
        await call("request_reveal", handle=a["handle"], label="Finance leads")
        _, q2 = await call("request_reveal", handle=b["handle"], label="Finance leads, men")
        check("flagged" in q2, "differencing attack flagged")

        err, msg = await call("sum", nonsense="x")
        check(err and "bad arguments" in msg, "bad arguments reported as a tool error")

        dumped = json.dumps([d, m, q, a, b, q2])
        check("hourly_rate_eur" in dumped and not any(k in dumped for k in ('"value"', '"result"')),
              "no decrypted value in any tool result")


def main() -> None:
    if not st.DATA.exists():
        sys.exit("data/employees.csv missing: run `pixi run make-data` first")
    print(f"backend: {os.environ.get('FHE_BACKEND', 'pyfhel')}; store: {_tmp}")
    owner.cmd_init(Namespace(force=False))
    anyio.run(run)
    print("ALL OK" if not failures else f"{failures} FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
