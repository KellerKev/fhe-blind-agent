"""An LLM agent that answers questions about data it cannot read.

    python -m blind.agent "What is the weekly labour cost of Sales in EUR (0.92 EUR per USD)?"
    python -m blind.agent --scripted      # same tool calls, no LLM (offline / tests)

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

DEFAULT_QUESTION = (
    "What is the total weekly labour cost of the Sales department in EUR "
    "(use 0.92 EUR per USD), and what is the average annual bonus across all employees?"
)

SYSTEM = """You are an analyst working on an encrypted payroll table.

You cannot see any value in the encrypted columns, and no tool will ever show you one.
Each tool returns a handle (such as h3) and a recipe describing how it was computed.
Plan the computation, call the tools, and for every number the user asked for, end
with request_reveal on a scalar handle. The data owner decides whether to decrypt.

Each encrypted value can go through a limited number of multiplications
(multiply, scale, filter_department and mean over a department each use one;
add, sum and mean over 'ALL' use none). Order steps so the budget lasts, and
filter early when it saves a level. Arithmetic is exact, so do not add rounding steps.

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
        print(f"model: {model} (local Ollama at {host})")

        def send(messages):
            return client.messages.create(model=model, max_tokens=16000, system=SYSTEM,
                                          tools=TOOLS, messages=messages)
        return send

    client = anthropic.Anthropic()
    model = model or MODEL
    print(f"model: {model} (Claude API)")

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
            print("[model declined]", getattr(resp, "stop_details", None))
            return
        messages.append({"role": "assistant", "content": resp.content})
        for block in resp.content:
            if block.type == "text" and block.text.strip():
                print(f"\n[agent] {block.text.strip()}")

        if resp.stop_reason != "tool_use":
            return

        results = []
        for block in resp.content:
            if block.type != "tool_use":
                continue
            results.append(_execute(tools, block.id, block.name, block.input))
        messages.append({"role": "user", "content": results})
    print(f"[stopped after {MAX_TURNS} turns]")


def _execute(tools: BlindTools, tool_id: str, name: str, args: dict) -> dict:
    print(f"\n[tool] {name}({json.dumps(args)})")
    try:
        out = tools.call(name, args)
        print(f"   -> {json.dumps(out)}")
        return {"type": "tool_result", "tool_use_id": tool_id, "content": json.dumps(out)}
    except ToolError as e:
        print(f"   -> error: {e}")
        return {"type": "tool_result", "tool_use_id": tool_id, "content": str(e), "is_error": True}


SCRIPT = [
    ("describe_dataset", {}),
    ("filter_department", {"source": "hours", "department": "Sales"}),
    ("multiply", {"a": "{1}", "b": "hourly_rate_usd"}),
    ("sum", {"source": "{2}"}),
    ("scale", {"source": "{3}", "factor": 0.92, "note": "USD to EUR"}),
    ("request_reveal", {"handle": "{4}", "label": "weekly labour cost, Sales, EUR"}),
    ("mean", {"source": "bonus_eur", "department": "ALL"}),
    ("request_reveal", {"handle": "{6}", "label": "average annual bonus, all employees, EUR"}),
]


def run_scripted(tools: BlindTools) -> None:
    """The plan a good agent would make for DEFAULT_QUESTION, without an LLM."""
    produced: dict[int, str] = {}
    for i, (name, args) in enumerate(SCRIPT):
        filled = {k: (produced[int(v[1:-1])] if isinstance(v, str) and v.startswith("{") else v)
                  for k, v in args.items()}
        res = _execute(tools, f"scripted-{i}", name, filled)
        out = json.loads(res["content"]) if not res.get("is_error") else {}
        if "handle" in out:
            produced[i] = out["handle"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?", default=DEFAULT_QUESTION)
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
        print(f"question (scripted plan): {DEFAULT_QUESTION}")
        run_scripted(tools)
    else:
        print(f"question: {args.question}")
        run_llm(args.question, tools, provider=args.provider, model=args.model)
    print("\nNext: the data owner runs `pixi run reveal` to decide what gets decrypted.")


if __name__ == "__main__":
    main()
