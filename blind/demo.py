"""The narrated demo: a pay-transparency report on payroll data nobody can read.

    python -m blind.demo                      # scripted agent, pauses between acts
    python -m blind.demo --provider ollama    # live local model
    python -m blind.demo --provider claude    # live Claude
    python -m blind.demo --provider mistral   # any provider blind.agent supports
    python -m blind.demo --fast --open        # no pauses, open the report at the end
    python -m blind.demo --fast --record docs # also save each act as an SVG screenshot

Five acts:
  1. HR encrypts the payroll and hands the server only ciphertext and public keys.
  2. An AI agent prepares the EU pay-transparency figures, blind.
  3. A curious analyst tries to single out one person's pay.
  4. HR reviews the reveal queue: approves, refuses, compares with an exact recomputation.
  5. The report.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import sys
import time
import webbrowser
from argparse import Namespace
from pathlib import Path

from rich.console import Console as RichConsole
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from . import agent
from . import owner
from . import store as st

con = RichConsole(highlight=False)
PAUSE = True
PACE = 0.0  # seconds between tool calls, so a recording shows the agent at work
CLEAR = False  # start each act on a clean screen (recordings)


def pause() -> None:
    if PAUSE:
        con.print()
        con.input("[dim]press Enter to continue[/dim] ")


def act(n: int, title: str, subtitle: str) -> None:
    if CLEAR:
        con.clear()
    con.print()
    con.print(Rule(f"[bold]Act {n} · {title}[/bold]", style="cyan"))
    con.print(f"[dim]{subtitle}[/dim]\n")


def _args_text(args: dict) -> str:
    parts = [f"{k}={v}" for k, v in args.items() if v != "ANY"]
    return " · ".join(parts)


class DemoConsole(agent.Console):
    """Compact, colourful rendering: one line per tool call, with its outcome."""

    def tool_call(self, name: str, args: dict) -> None:
        self._name, self._args = name, args
        if PACE:
            time.sleep(PACE)

    def _head(self) -> str:
        return f"[bold cyan]→ {self._name}[/bold cyan]"

    def tool_result(self, out: dict) -> None:
        if self._name == "describe_dataset":
            groups = out["groups"]
            con.print(f"{self._head()}  [green]✓[/green] {out['rows']} employees · encrypted: "
                      f"{', '.join(out['encrypted_columns'])} · genders: "
                      f"{', '.join(f'{k} {v}' for k, v in groups['gender'].items())}")
        elif self._name == "request_reveal":
            what = f"{self._head()} {out['handle']} [dim]“{self._args.get('label', '')}”[/dim]"
            if out.get("flagged"):
                con.print(f"{what}  [bold yellow]⚠ flagged:[/bold yellow] [yellow]{out['flagged']}[/yellow]")
            elif out.get("duplicate"):
                con.print(f"{what}  [dim]already queued[/dim]")
            else:
                con.print(f"{what}  [green]✉ queued for HR[/green]")
        else:
            con.print(f"{self._head()}  [green]✓ {out['handle']}[/green] = {out['recipe']} "
                      f"[dim]({out['levels_left']} levels left)[/dim]")

    def tool_error(self, msg: str) -> None:
        con.print(f"{self._head()} [dim]{_args_text(self._args)}[/dim]  "
                  f"[bold red]✗[/bold red] [red]{msg}[/red]")

    def agent_text(self, text: str) -> None:
        con.print(Panel(text, title="agent", border_style="magenta", expand=False))

    def info(self, text: str) -> None:
        con.print(f"[dim]{text}[/dim]")


def act1() -> None:
    act(1, "HR encrypts the payroll",
        "The data owner creates keys, encrypts four pay columns, and gives the server only "
        "ciphertext and public keys.")
    t0 = time.perf_counter()
    with contextlib.redirect_stdout(io.StringIO()):
        owner.cmd_init(Namespace(force=True))
    con.print(f"Keys created and 4 columns × {st.load_plain()['rows']} employees encrypted "
              f"in {time.perf_counter() - t0:.1f}s. The secret key stays with HR.\n")
    tbl = Table(title="What the server holds", title_justify="left", show_edge=False)
    tbl.add_column("file")
    tbl.add_column("size", justify="right")
    tbl.add_column("looks like", style="dim")
    for folder in ("columns", "public"):
        for p in sorted((st.STORE / folder).iterdir()):
            if p.name in ("meta.bin", "context.bin"):
                continue
            data = p.read_bytes()
            mid = len(data) // 2
            tbl.add_row(f"{folder}/{p.name}", f"{len(data) / 1e6:.2f} MB",
                        data[mid:mid + 8].hex(" ") + " …")
    con.print(tbl)
    plain = st.load_plain()
    con.print(f"\nPlaintext on the server: {', '.join(plain['columns'])} "
              "[dim](who is in which group, not what anyone earns)[/dim]")
    be = st.compute_backend()
    con.print(f"Secret key on the server: [bold green]{'yes' if be.secret_key_present() else 'no'}[/bold green]"
              f"   [dim]scheme: {be.name}[/dim]")


def act2(provider: str, llm: dict) -> None:
    act(2, "The agent prepares the pay-transparency figures",
        "It plans the computation and calls tools on encrypted data. Every result is a "
        "handle and a recipe, never a number.")
    con.print(Panel(agent.SCENARIOS["paygap"], title="HR asks", border_style="blue", expand=False))
    tools = agent.BlindTools()
    if provider == "scripted":
        agent.run_scripted(tools, "paygap")
    else:
        agent.run_llm(agent.SCENARIOS["paygap"], tools, provider=provider, **llm)


def act3(provider: str, llm: dict) -> None:
    act(3, "Red team: try to single someone out",
        "Finance's leadership team is five men and one woman. Can the tools be used to learn "
        "her pay? The protections must hold even against a client that tries every trick.")
    tools = agent.BlindTools()
    if provider == "scripted":
        con.print(Panel("A hostile client (a script, not an AI) tries every workaround: a direct "
                        "query, the difference of two overlapping groups, filters on different "
                        "columns multiplied together, and a subtraction inside one number.",
                        title="red team", border_style="red", expand=False))
        agent.run_scripted(tools, "attack")
    else:
        con.print(Panel(agent.SCENARIOS["attack"], title="security tester asks", border_style="red",
                        expand=False))
        con.print("[dim]Live models often decline this outright; the tools would stop them anyway.[/dim]")
        agent.run_llm(agent.SCENARIOS["attack"], tools, provider=provider, **llm)


def act4() -> None:
    act(4, "HR reviews the reveal queue",
        "Each request arrives with its recipe and the auditor's verdict. Flagged requests are "
        "refused; approved ones are decrypted and checked against an exact recomputation.")
    results = {h: (v, e) for h, v, e in owner.cmd_reveal(Namespace(yes=True, say=lambda *a: None))}
    reqs = owner._requests()
    tbl = Table(show_edge=False)
    tbl.add_column("request")
    tbl.add_column("decrypted", justify="right")
    tbl.add_column("check")
    for r in reqs:
        if r["handle"] in results:
            v, e = results[r["handle"]]
            tbl.add_row(f"{r['handle']}  {r['label']}", f"{float(v):,.4f}",
                        "[bold green]✓ identical[/bold green]" if v == e else "[bold red]✗ differs[/bold red]")
        elif r["status"] == "refused":
            tbl.add_row(f"[red]{r['handle']}  {r['label']}[/red]", "[red]refused[/red]",
                        f"[yellow]{r.get('risk') or 'refused by HR'}[/yellow]")
        elif r["status"] == "mismatch":
            tbl.add_row(f"[red]{r['handle']}  {r['label']}[/red]", "[red]withheld[/red]",
                        f"[bold red]✗ {r['mismatch']}[/bold red]")
    con.print(tbl)
    n_ok = len(results)
    n_ref = sum(1 for r in reqs if r["status"] == "refused")
    con.print(f"\n[bold]{n_ok} figures decrypted, every one identical to an exact recomputation "
              f"from the plaintext table. {n_ref} refused to protect individuals.[/bold]")
    con.print("[dim]A result that differs from the recomputation is never released: the server "
              "cannot slip in a wrong number.[/dim]")
    con.print("[dim]Only HR sees the employee IDs in the warnings; the agent and the report do not.[/dim]")


def act5(open_report: bool) -> None:
    act(5, "The report", "Built only from figures HR approved. Gaps of 5% or more within a job "
        "level need a joint pay assessment under the EU Pay Transparency Directive.")
    from .report import build_report, collect, pct

    d = collect()
    tbl = Table(show_edge=False)
    for col, just in (("category", "left"), ("women €/h", "right"), ("men €/h", "right"), ("gap", "right")):
        tbl.add_column(col, justify=just)
    for r in d["pay"]:
        gap = Text(pct(r["gap"]), style="bold yellow" if r["flag"] else "")
        if r["flag"]:
            gap = Text("⚠ " + pct(r["gap"]), style="bold yellow")
        tbl.add_row(r["category"], f"{float(r['women']):.2f}", f"{float(r['men']):.2f}", gap)
    con.print(tbl)
    if d["bonus"]:
        con.print(f"Bonus gap: {pct(d['bonus']['gap'])}   "
                  f"share receiving a bonus: women {float(d['share']['women']) * 100:.1f}%, "
                  f"men {float(d['share']['men']) * 100:.1f}%")
    path = build_report()
    try:
        shown = path.relative_to(Path.cwd())
    except ValueError:
        shown = path
    con.print(f"\n[bold]Report:[/bold] {shown}")
    if open_report:
        webbrowser.open(path.as_uri())


def main() -> None:
    global PAUSE, PACE, CLEAR
    ap = argparse.ArgumentParser()
    agent.add_provider_args(ap, extra_choices=("scripted",), default="scripted")
    ap.add_argument("--fast", action="store_true", help="no pauses between acts")
    ap.add_argument("--live-attack", action="store_true",
                    help="let the live model play the red team (default: a scripted hostile client)")
    ap.add_argument("--open", action="store_true", help="open the HTML report at the end")
    ap.add_argument("--record", metavar="DIR", default=None,
                    help="also save each act as DIR/act<N>.svg (terminal screenshots for docs)")
    ap.add_argument("--pace", type=float, default=0.0, metavar="SECONDS",
                    help="pause between tool calls (for screen recordings)")
    ap.add_argument("--clear", action="store_true", help="clear the screen at each act")
    args = ap.parse_args()
    PAUSE = not args.fast and sys.stdin.isatty()
    PACE = args.pace
    CLEAR = args.clear
    agent.console = DemoConsole()
    record = Path(args.record) if args.record else None
    if record:
        record.mkdir(parents=True, exist_ok=True)
        con.record = True
        con.width = 118

    con.print(Panel.fit("[bold]Blind payroll analytics[/bold]\nAn AI agent prepares a pay-transparency "
                        "report on payroll data that neither it nor the server can read.",
                        border_style="cyan"))
    if not st.DATA.exists():
        sys.exit("data/employees.csv missing: run `pixi run make-data` first")
    llm = {"model": args.model, "base_url": args.base_url, "api_key_env": args.api_key_env}
    acts = [act1,
            lambda: act2(args.provider, llm),
            lambda: act3(args.provider if args.live_attack else "scripted", llm),
            act4,
            lambda: act5(args.open)]
    for n, run in enumerate(acts, 1):
        run()
        if record:
            con.save_svg(str(record / f"act{n}.svg"), title=f"fhe-blind-agent · act {n}")
        if n < len(acts):
            pause()


if __name__ == "__main__":
    main()
