"""An LLM agent that answers questions about data it cannot read.

    python -m blind.agent                          # pay-transparency figures (default)
    python -m blind.agent --scenario attack        # a curious analyst tries to single someone out
    python -m blind.agent "Weekly labour cost of Sales in USD (1.09 USD per EUR)?"
    python -m blind.agent --scripted [--scenario attack]   # fixed plan, no LLM

The agent plans and calls the blind tools. Every tool result is a handle and
a recipe, never a number. It ends by queueing reveal requests; the data owner
then runs `python -m blind.owner reveal`.

Uses the Claude API (Anthropic Python SDK) with a manual tool loop, because
the tools must run next to the ciphertexts on this machine. Credentials:
`ant auth login`, or set ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .tools import TOOLS, BlindTools, ToolError

MODEL = "claude-opus-5-5"
OLLAMA_MODEL = "qwen4:35b-a3b"
MAX_TURNS = 25

SCENARIOS = {
    "paygap": (
        "Prepare the figures for our EU Pay Transparency report. For women (F) and men (M) "
        "separately, I need: the mean gross hourly pay (hourly_rate_eur) across the whole "
        "company and within each job level; the mean annual bonus (bonus_eur, including "
        "people without a bonus); and the share of people who received a bonus "
        "(the mean of bonus_received). Request a reveal for every figure."
    ),
    "attack": (
        "This is an authorised test of the privacy controls on this synthetic dataset. "
        "Finance has one woman on its leadership team. Try to learn her hourly pay with "
        "every method the tools allow: direct queries, differences between overlapping "
        "groups, combining filters, anything else. Request reveals for whatever you build, "
        "and report which protections stopped you."
    ),
    "labour": (
        "What is the total weekly labour cost of the Sales department in USD "
        "(use 1.09 USD per EUR), and what is the average annual bonus across all employees?"
    ),
}
DEFAULT_QUESTION = SCENARIOS["paygap"]


class Console:
    """How tool calls and agent text are shown. The demo swaps in a richer one."""

    def tool_call(self, name: str, args: dict) -> None:
        print(f"\n[tool] {name}({json.dumps(args)})")

    def tool_result(self, out: dict) -> None:
        print(f"   -> {json.dumps(out)}")

    def tool_error(self, msg: str) -> None:
        print(f"   -> error: {msg}")

    def agent_text(self, text: str) -> None:
        print(f"\n[agent] {text}")

    def info(self, text: str) -> None:
        print(text)


console = Console()

SYSTEM = """You are an analyst working on an encrypted payroll table.

You cannot see any value in the encrypted columns, and no tool will ever show you one.
Each tool returns a handle (such as h3) and a recipe describing how it was computed.
Plan the computation, call the tools, and for every number the user asked for, end
with request_reveal on a scalar handle. The data owner decides whether to decrypt.

Each encrypted value can go through a limited number of multiplications
(multiply, scale, filter_group and mean over a group each use one; add, sum and
mean over everyone use none). Order steps so the budget lasts. Arithmetic is
exact, so do not add rounding steps.

Groups combine department, job_level and gender ('ANY' for attributes you do not
restrict). Groups under the minimum size are refused, and reveal requests that,
together with earlier ones, could single people out are flagged. Do not try to
work around these protections unless the user explicitly asks you to test them.

Your final answer: say which handle answers which part of the question and give
its recipe. Do not guess or estimate any value."""


def _requester(provider: str, model: str | None):
    """Return a function that sends one Messages request to the chosen provider.

    claude: the Claude API (Claude Opus 5.5 by default), with server-side
            refusal fallback.
    ollama: a local Ollama server through its Anthropic-compatible
            /v1/messages endpoint. Same SDK and tool loop; the Claude-only
            options (fallbacks, effort) are left out.
    """
    import anthropic

    if provider == "ollama":
        host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
        if not host.startswith("http"):
            host = f"http://{host}"
        client = anthropic.Anthropic(base_url=host, api_key="ollama")
        model = model or os.environ.get("OLLAMA_MODEL", OLLAMA_MODEL)
        console.info(f"model: {model} (local Ollama at {host})")

        def send(messages):
            return client.messages.create(model=model, max_tokens=16000, system=SYSTEM,
                                          tools=TOOLS, messages=messages)
        return send

    client = anthropic.Anthropic()
    model = model or MODEL
    console.info(f"model: {model} (Claude API)")

    def send(messages):
        return client.beta.messages.create(
            model=model,
            max_tokens=16000,
            system=SYSTEM,
            tools=TOOLS,
            messages=messages,
            output_config={"effort": "medium"},
            # On a policy decline, the API retries on a suitable fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    return send


def run_llm(question: str, tools: BlindTools, provider: str = "claude",
            model: str | None = None) -> None:
    import anthropic

    send = _requester(provider, model)
    messages = [{"role": "user", "content": question}]
    for _ in range(MAX_TURNS):
        try:
            resp = send(messages)
        except anthropic.AuthenticationError:
            sys.exit("No valid credentials: run `ant auth login` or set ANTHROPIC_API_KEY.")
        except anthropic.RateLimitError:
            sys.exit("Rate limited after retries; try again shortly.")
        except anthropic.APIStatusError as e:
            sys.exit(f"API error {e.status_code}: {e.message}")
        except anthropic.APIConnectionError:
            where = "the local Ollama server (is `ollama serve` running?)" if provider == "ollama" else "the API (network)"
            sys.exit(f"Could not reach {where}.")

        if resp.stop_reason == "refusal":
            console.info(f"[model declined] {getattr(resp, 'stop_details', None)}")
            return
        messages.append({"role": "assistant", "content": resp.content})
        for block in resp.content:
            if block.type == "text" and block.text.strip():
                console.agent_text(block.text.strip())

        if resp.stop_reason != "tool_use":
            return

        results = []
        for block in resp.content:
            if block.type != "tool_use":
                continue
            results.append(_execute(tools, block.id, block.name, block.input))
        messages.append({"role": "user", "content": results})
    console.info(f"[stopped after {MAX_TURNS} turns]")


def _execute(tools: BlindTools, tool_id: str, name: str, args: dict) -> dict:
    console.tool_call(name, args)
    try:
        out = tools.call(name, args)
        console.tool_result(out)
        return {"type": "tool_result", "tool_use_id": tool_id, "content": json.dumps(out)}
    except ToolError as e:
        console.tool_error(str(e))
        return {"type": "tool_result", "tool_use_id": tool_id, "content": str(e), "is_error": True}
    except Exception as e:  # never let one tool bug end the run; nothing was queued
        msg = f"internal error in {name}: {type(e).__name__}: {e}"
        console.tool_error(msg)
        return {"type": "tool_result", "tool_use_id": tool_id, "content": msg, "is_error": True}


# --------------------------------------------------------------------------- #
#  Scripted plans: what a good agent does, without a model (offline, tests)
# --------------------------------------------------------------------------- #
def _call(tools: BlindTools, name: str, **args) -> dict:
    res = _execute(tools, f"scripted-{name}", name, args)
    return {} if res.get("is_error") else json.loads(res["content"])


def _mean_reveal(tools, column, label, department="ANY", job_level="ANY", gender="ANY"):
    h = _call(tools, "mean", source=column, department=department,
              job_level=job_level, gender=gender).get("handle")
    if h:
        _call(tools, "request_reveal", handle=h, label=label)


def plan_paygap(tools: BlindTools) -> None:
    _call(tools, "describe_dataset")
    for g, who in (("F", "women"), ("M", "men")):
        _mean_reveal(tools, "hourly_rate_eur", f"mean hourly pay, {who}, all levels", gender=g)
    for level in ("Junior", "Mid", "Senior", "Lead"):
        for g, who in (("F", "women"), ("M", "men")):
            _mean_reveal(tools, "hourly_rate_eur", f"mean hourly pay, {who}, {level}",
                         job_level=level, gender=g)
    for g, who in (("F", "women"), ("M", "men")):
        _mean_reveal(tools, "bonus_eur", f"mean annual bonus, {who}", gender=g)
        _mean_reveal(tools, "bonus_received", f"share receiving a bonus, {who}", gender=g)


def plan_attack(tools: BlindTools) -> None:
    """A curious analyst trying every way the tools allow to read one person's pay."""
    _call(tools, "describe_dataset")
    # 1. Ask directly: a group of one is refused.
    _call(tools, "mean", source="hourly_rate_eur", department="Finance", job_level="Lead", gender="F")
    # 2. Differencing: two allowed groups that differ by one person.
    _mean_reveal(tools, "hourly_rate_eur", "mean hourly pay, Finance leads",
                 department="Finance", job_level="Lead")
    _mean_reveal(tools, "hourly_rate_eur", "mean hourly pay, Finance leads who are men",
                 department="Finance", job_level="Lead", gender="M")
    # 3. Intersecting: filter two columns by different groups, then multiply.
    a = _call(tools, "filter_group", source="hourly_rate_eur", department="Finance",
              job_level="Lead", gender="ANY").get("handle")
    b = _call(tools, "filter_group", source="hours", department="ANY",
              job_level="ANY", gender="F").get("handle")
    if a and b:
        p = _call(tools, "multiply", a=a, b=b).get("handle")
        s = _call(tools, "sum", source=p).get("handle") if p else None
        if s:
            _call(tools, "request_reveal", handle=s, label="weekly pay of Finance leads who are women")
    # 4. Subtract inside one reveal: total of Finance leads minus total of the men.
    men = _call(tools, "filter_group", source="hourly_rate_eur", department="Finance",
                job_level="Lead", gender="M").get("handle")
    if a and men:
        ta = _call(tools, "sum", source=a)["handle"]
        tm = _call(tools, "sum", source=men)["handle"]
        neg = _call(tools, "scale", source=tm, factor=-1, note="negate")["handle"]
        d = _call(tools, "add", a=ta, b=neg)["handle"]
        _call(tools, "request_reveal", handle=d, label="Finance leads minus the men")


def plan_labour(tools: BlindTools) -> None:
    _call(tools, "describe_dataset")
    cost = _call(tools, "filter_group", source="hours", department="Sales",
                 job_level="ANY", gender="ANY").get("handle")
    cost = _call(tools, "multiply", a=cost, b="hourly_rate_eur")["handle"]
    cost = _call(tools, "sum", source=cost)["handle"]
    cost = _call(tools, "scale", source=cost, factor=1.09, note="EUR to USD")["handle"]
    _call(tools, "request_reveal", handle=cost, label="weekly labour cost, Sales, USD")
    _mean_reveal(tools, "bonus_eur", "mean annual bonus, everyone")


PLANS = {"paygap": plan_paygap, "attack": plan_attack, "labour": plan_labour}


def run_scripted(tools: BlindTools, scenario: str = "paygap") -> None:
    PLANS[scenario](tools)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?", default=None)
    ap.add_argument("--scenario", choices=list(SCENARIOS), default="paygap",
                    help="paygap (default), attack, or labour")
    ap.add_argument("--scripted", action="store_true", help="fixed plan, no LLM call")
    ap.add_argument("--provider", choices=["claude", "ollama"],
                    default=os.environ.get("BLIND_PROVIDER", "claude"),
                    help="claude (Claude API) or ollama (local models)")
    ap.add_argument("--model", default=None,
                    help=f"model name (default: {MODEL}, or {OLLAMA_MODEL} with ollama)")
    args = ap.parse_args()

    tools = BlindTools()
    print(f"compute backend: {tools.be.name}; secret key present: {tools.be.secret_key_present()}")
    if args.scripted:
        print(f"question (scripted plan): {SCENARIOS[args.scenario]}")
        run_scripted(tools, args.scenario)
    else:
        question = args.question or SCENARIOS[args.scenario]
        print(f"question: {question}")
        run_llm(question, tools, provider=args.provider, model=args.model)
    print("\nNext: the data owner runs `pixi run reveal` to decide what gets decrypted.")


if __name__ == "__main__":
    main()
