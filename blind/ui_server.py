"""The browser demo: the same five acts as `blind.demo`, for people who don't live in a terminal.

    python -m blind.ui_server                # http://127.0.0.1:8000
    python -m blind.ui_server --port 8080
    python -m blind.ui_server --host 0.0.0.0   # only inside a container

One process plays every role, so the page can show them side by side:
HR (holds the secret key), the server (ciphertext and public keys) and the
AI agent (handles and recipes). The agent and the tools are exactly the ones
the terminal demo, the CLI and the MCP server use.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import queue
import threading
import time
from argparse import Namespace
from fractions import Fraction
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agent, owner
from . import store as st
from .tools import BlindTools

UI = Path(__file__).resolve().parent / "ui"
app = FastAPI(title="fhe-blind-agent demo", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=UI), name="static")

_run_lock = threading.Lock()  # one agent run at a time
PACE = 0.25                   # seconds between scripted tool calls, so people can follow


# --------------------------------------------------------------------------- #
#  Pages
# --------------------------------------------------------------------------- #
@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((UI / "index.html").read_text())


@app.get("/logo.svg")
def logo() -> FileResponse:
    return FileResponse(st.ROOT / "docs" / "logo.svg", media_type="image/svg+xml")


@app.get("/report")
def report() -> FileResponse:
    from .report import build_report
    return FileResponse(build_report(), media_type="text/html")


# --------------------------------------------------------------------------- #
#  Act 1: HR encrypts
# --------------------------------------------------------------------------- #
def _preview(n: int = 8) -> list[dict]:
    """The first rows as HR sees them, and as the server stores them."""
    _, table, plain = owner.read_table()
    cols = plain
    rows = []
    for i in range(n):
        rows.append({
            "employee_id": cols["employee_id"][i], "department": cols["department"][i],
            "job_level": cols["job_level"][i], "gender": cols["gender"][i],
            "hours": float(table["hours"][i]), "hourly_rate_eur": float(table["hourly_rate_eur"][i]),
            "bonus_eur": float(table["bonus_eur"][i]),
        })
    return rows


def _server_files() -> list[dict]:
    out = []
    for folder in ("columns", "public"):
        d = st.STORE / folder
        if not d.exists():
            continue
        for p in sorted(d.iterdir()):
            if p.name in ("meta.bin", "context.bin"):
                continue
            data = p.read_bytes()
            mid = len(data) // 2
            out.append({"name": f"{folder}/{p.name}", "mb": round(len(data) / 1e6, 2),
                        "sample": data[mid:mid + 24].hex(" ")})
    return out


@app.get("/api/state")
def state() -> dict:
    encrypted = (st.STORE / "columns").exists()
    reqs = owner._requests() if encrypted else []
    return {
        "data": st.DATA.exists(),
        "encrypted": encrypted,
        "rows": st.load_plain()["rows"] if encrypted else None,
        "requests": len(reqs),
        "pending": sum(r["status"] == "pending" for r in reqs),
        "providers": ["scripted", *agent.PROVIDERS],
        "defaults": {"claude": agent.MODEL, "ollama": agent.OLLAMA_MODEL,
                     "mistral": agent.OPENAI_COMPATIBLE["mistral"][2]},
    }


@app.post("/api/encrypt")
def encrypt() -> dict:
    if not st.DATA.exists():
        raise HTTPException(400, "no data yet: run `pixi run make-data`")
    t0 = time.perf_counter()
    with contextlib.redirect_stdout(io.StringIO()):
        owner.cmd_init(Namespace(force=True))
    seconds = time.perf_counter() - t0
    be = st.compute_backend()
    plain = st.load_plain()
    return {"seconds": round(seconds, 2), "rows": plain["rows"], "files": _server_files(),
            "plaintext_columns": list(plain["columns"]), "scheme": be.name,
            "secret_key_on_server": be.secret_key_present(), "preview": _preview()}


# --------------------------------------------------------------------------- #
#  Acts 2 and 3: the agent, streamed
# --------------------------------------------------------------------------- #
class _StreamConsole(agent.Console):
    """Sends every tool call and result to the browser as it happens."""

    def __init__(self, q: queue.Queue, pace: float):
        self.q, self.pace = q, pace

    def tool_call(self, name, args):
        if self.pace:
            time.sleep(self.pace)
        self.q.put({"type": "call", "name": name, "args": args})

    def tool_result(self, out):
        self.q.put({"type": "result", "out": out})

    def tool_error(self, msg):
        self.q.put({"type": "error", "msg": msg})

    def agent_text(self, text):
        self.q.put({"type": "text", "text": text})

    def info(self, text):
        self.q.put({"type": "info", "text": text})


@app.get("/api/run")
async def run(scenario: str = "paygap", provider: str = "scripted", model: str = "",
              base_url: str = "", api_key_env: str = "") -> StreamingResponse:
    if scenario not in agent.SCENARIOS:
        raise HTTPException(400, f"unknown scenario {scenario}")
    if provider not in ("scripted", *agent.PROVIDERS):
        raise HTTPException(400, f"unknown provider {provider}")
    if not (st.STORE / "columns").exists():
        raise HTTPException(400, "encrypt the payroll first")
    if not _run_lock.acquire(blocking=False):
        raise HTTPException(409, "another run is in progress")

    q: queue.Queue = queue.Queue()

    def work() -> None:
        old = agent.console
        try:
            agent.console = _StreamConsole(q, PACE if provider == "scripted" else 0)
            tools = BlindTools()
            if provider == "scripted":
                agent.run_scripted(tools, scenario)
            else:
                with contextlib.redirect_stdout(io.StringIO()):
                    agent.run_llm(agent.SCENARIOS[scenario], tools, provider=provider,
                                  model=model or None, base_url=base_url or None,
                                  api_key_env=api_key_env or None)
        except SystemExit as e:  # the agent's own error messages (missing key, no server, ...)
            q.put({"type": "fatal", "msg": str(e)})
        except Exception as e:
            q.put({"type": "fatal", "msg": f"{type(e).__name__}: {e}"})
        finally:
            agent.console = old
            q.put({"type": "done"})
            _run_lock.release()

    threading.Thread(target=work, daemon=True).start()

    async def events():
        yield _sse({"type": "start", "question": agent.SCENARIOS[scenario], "provider": provider})
        while True:
            ev = await asyncio.to_thread(q.get)
            yield _sse(ev)
            if ev["type"] == "done":
                break

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})


def _sse(ev: dict) -> str:
    return f"data: {json.dumps(ev)}\n\n"


# --------------------------------------------------------------------------- #
#  Act 4: HR decides
# --------------------------------------------------------------------------- #
def _view(i: int, r: dict) -> dict:
    v = {"index": i, "handle": r["handle"], "label": r["label"], "recipe": r["recipe"],
         "status": r["status"], "risk": r.get("risk"), "mismatch": r.get("mismatch")}
    if r.get("value"):
        x = Fraction(r["value"])
        v.update(value=float(x), exact=r["value"], identical=r.get("identical", True))
    return v


@app.get("/api/requests")
def requests() -> list[dict]:
    return [_view(i, r) for i, r in enumerate(owner._requests())]


class Decision(BaseModel):
    index: int
    approve: bool


@app.post("/api/decide")
def decide(d: Decision) -> dict:
    reqs = owner._requests()
    if not 0 <= d.index < len(reqs):
        raise HTTPException(404, "no such request")
    return _view(d.index, owner.decide(d.index, d.approve))


@app.post("/api/decide-safe")
def decide_safe() -> list[dict]:
    """Approve every request the auditor did not flag; refuse the flagged ones."""
    for i, r in enumerate(owner._requests()):
        if r["status"] == "pending":
            owner.decide(i, approve=not r.get("risk"))
    return requests()


@app.post("/api/tamper")
def tamper_one() -> dict:
    """Play a dishonest server: shift one pending result by one unit, with the public key only."""
    from . import tamper
    for i, r in enumerate(owner._requests()):
        if r["status"] == "pending" and not r.get("risk"):
            tamper.shift(r["handle"], 1)
            return {"index": i, "handle": r["handle"], "label": r["label"]}
    raise HTTPException(409, "no pending request left to tamper with")


# --------------------------------------------------------------------------- #
#  Act 5: the report
# --------------------------------------------------------------------------- #
@app.get("/api/report")
def report_data() -> dict:
    from .report import collect
    d = collect()
    pay = [{"category": r["category"], "women": float(r["women"]), "men": float(r["men"]),
            "gap": float(r["gap"]), "flag": r["flag"], "n_women": r["n_women"], "n_men": r["n_men"]}
           for r in d["pay"]]
    bonus = d["bonus"] and {k: float(v) for k, v in d["bonus"].items() if v is not None}
    share = d["share"] and {k: float(v) for k, v in d["share"].items()}
    return {"pay": pay, "bonus": bonus, "share": share, "refused": len(d["refused"]), "withheld": len(d["withheld"]),
            "revealed": len(d["provenance"])}


def main() -> None:
    import uvicorn

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    if not st.DATA.exists():
        from . import make_data
        with contextlib.redirect_stdout(io.StringIO()):
            make_data.main()
    print(f"fhe-blind-agent demo on http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
