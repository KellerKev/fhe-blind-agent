"""An LLM agent that answers questions about data it cannot read.

    python -m blind.agent                          # pay-transparency figures (default)
    python -m blind.agent --scenario attack        # a curious analyst tries to single someone out
    python -m blind.agent "Weekly labour cost of Sales in USD (1.09 USD per EUR)?"
    python -m blind.agent --scripted [--scenario attack]   # fixed plan, no LLM

The agent plans and calls the blind tools. Every tool result is a handle and
a recipe, never a number. It ends by queueing reveal requests; the data owner
then runs `python -m blind.owner reveal`.

Providers (a manual tool loop, because the tools must run next to the
ciphertexts on this machine):
    --provider claude       Claude API (`ant auth login` or ANTHROPIC_API_KEY)
    --provider ollama       Ollama: local, OLLAMA_HOST=another machine, or
                            OLLAMA_HOST=https://ollama.com + OLLAMA_API_KEY
    --provider openai | nebius | mistral | openrouter   Chat Completions + API key
    --provider compat --base-url URL   LM Studio, vLLM, llama.cpp, LiteLLM, ...
A chat subscription without API access can use the MCP server instead
(`python -m blind.mcp_server`).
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


# --------------------------------------------------------------------------- #
#  Providers
# --------------------------------------------------------------------------- #
# Chat Completions endpoints: (base URL, API key env var, default model or None).
# A provider without a default model needs --model (or BLIND_MODEL): their
# catalogues change too often to hard-code one.
OPENAI_COMPATIBLE = {
    "openai":     ("https://api.openai.com/v1", "OPENAI_API_KEY", None),
    "nebius":     ("https://api.tokenfactory.nebius.com/v1/", "NEBIUS_API_KEY", None),
    "mistral":    ("https://api.mistral.ai/v1", "MISTRAL_API_KEY", "mistral-medium-latest"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", None),
    # LM Studio, vLLM, llama.cpp, LiteLLM, Ollama's /v1, ...: pass --base-url, and
    # --api-key-env if the server needs a key (none is sent otherwise).
    "compat":     (None, None, None),
}
PROVIDERS = ["claude", "ollama", *OPENAI_COMPATIBLE]


def add_provider_args(ap: argparse.ArgumentParser, extra_choices: tuple[str, ...] = (),
                      default: str = "claude") -> None:
    ap.add_argument("--provider", choices=[*extra_choices, *PROVIDERS],
                    default=os.environ.get("BLIND_PROVIDER", default),
                    help="claude, ollama (local, remote or ollama.com), or a Chat Completions "
                         "endpoint: " + ", ".join(OPENAI_COMPATIBLE))
    ap.add_argument("--model", default=os.environ.get("BLIND_MODEL"),
                    help=f"model id (defaults: claude {MODEL}, ollama {OLLAMA_MODEL}, "
                         "mistral mistral-medium-latest; others need it)")
    ap.add_argument("--base-url", default=os.environ.get("BLIND_BASE_URL"),
                    help="endpoint for --provider compat (e.g. http://localhost:1234/v1), "
                         "or to override a preset")
    ap.add_argument("--api-key-env", default=os.environ.get("BLIND_API_KEY_ENV"),
                    help="name of the env var holding the API key (overrides the preset's)")


def _claude_send(model: str | None):
    """The Claude API, with server-side refusal fallback. Credentials:
    `ant auth login` or ANTHROPIC_API_KEY."""
    import anthropic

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


def _ollama_send(model: str | None, base_url: str | None):
    """Ollama through its Anthropic-compatible /v1/messages endpoint. Same SDK
    and tool loop as Claude, without the Claude-only options.

    OLLAMA_HOST picks the server: localhost (default), another machine, or
    https://ollama.com with OLLAMA_API_KEY for Ollama Cloud. Cloud models
    (names ending in -cloud) also work through a signed-in local daemon.
    """
    import anthropic

    host = base_url or os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    if not host.startswith("http"):
        host = f"http://{host}"
    # One explicit credential (the SDK takes only one, and sends it as a Bearer
    # token). Passing it also stops the SDK from reading ANTHROPIC_API_KEY, a key
    # that must never go to another host. Local Ollama ignores the placeholder.
    client = anthropic.Anthropic(base_url=host, api_key=os.environ.get("OLLAMA_API_KEY") or "ollama")
    model = model or os.environ.get("OLLAMA_MODEL", OLLAMA_MODEL)
    console.info(f"model: {model} (Ollama at {host})")

    def send(messages):
        return client.messages.create(model=model, max_tokens=16000, system=SYSTEM,
                                      tools=TOOLS, messages=messages)
    return send


def _connection_hint(provider: str, where: str) -> str:
    if provider == "ollama":
        return f"Could not reach Ollama at {where} (is `ollama serve` running? OLLAMA_HOST?)."
    return f"Could not reach {where}."


def run_llm(question: str, tools: BlindTools, provider: str = "claude",
            model: str | None = None, base_url: str | None = None,
            api_key_env: str | None = None) -> None:
    if provider in OPENAI_COMPATIBLE:
        return run_chat_completions(question, tools, provider, model, base_url, api_key_env)

    import anthropic

    send = _ollama_send(model, base_url) if provider == "ollama" else _claude_send(model)
    messages = [{"role": "user", "content": question}]
    for _ in range(MAX_TURNS):
        try:
            resp = send(messages)
        except anthropic.AuthenticationError:
            if provider == "ollama":
                sys.exit("Ollama rejected the credentials: check OLLAMA_API_KEY (needed for ollama.com).")
            sys.exit("No valid credentials: run `ant auth login` or set ANTHROPIC_API_KEY.")
        except anthropic.RateLimitError:
            sys.exit("Rate limited after retries; try again shortly.")
        except anthropic.APIStatusError as e:
            sys.exit(f"API error {e.status_code}: {e.message}")
        except TypeError as e:  # the SDK found no credentials at all
            if "authentication" not in str(e):
                raise
            sys.exit("No Claude credentials: run `ant auth login` or set ANTHROPIC_API_KEY.")
        except anthropic.APIConnectionError:
            sys.exit(_connection_hint(provider, base_url or os.environ.get("OLLAMA_HOST", "localhost:11434"))
                     if provider == "ollama" else "Could not reach the Claude API (network).")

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


def openai_tools(strict: bool) -> list[dict]:
    """TOOLS in the Chat Completions function format."""
    out = []
    for t in TOOLS:
        fn = {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}
        if strict:
            fn["strict"] = True
        out.append({"type": "function", "function": fn})
    return out


def run_chat_completions(question: str, tools: BlindTools, provider: str, model: str | None,
                         base_url: str | None, api_key_env: str | None) -> None:
    """The same tool loop over an OpenAI-compatible Chat Completions endpoint."""
    import openai

    preset_url, preset_env, preset_model = OPENAI_COMPATIBLE[provider]
    base_url = base_url or preset_url
    if not base_url:
        sys.exit("--provider compat needs --base-url (e.g. http://localhost:1234/v1 for LM Studio, "
                 "http://localhost:8000/v1 for vLLM, http://localhost:11434/v1 for Ollama).")
    model = model or preset_model
    if not model:
        sys.exit(f"--provider {provider} needs --model (or BLIND_MODEL).")
    key_env = api_key_env or preset_env
    # Only the chosen provider's key is sent, and only to its own endpoint.
    key = os.environ.get(key_env) if key_env else None
    if key_env and not key:
        sys.exit(f"Set {key_env} (the API key for {base_url}).")
    client = openai.OpenAI(base_url=base_url, api_key=key or "none")
    console.info(f"model: {model} ({provider} at {base_url})")

    fn_tools = openai_tools(strict=(provider == "openai"))
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]
    for _ in range(MAX_TURNS):
        try:
            resp = client.chat.completions.create(model=model, messages=messages, tools=fn_tools)
        except openai.AuthenticationError:
            sys.exit(f"{base_url} rejected the API key in {key_env}." if key_env else
                     f"{base_url} needs an API key: pass --api-key-env NAME.")
        except openai.RateLimitError:
            sys.exit("Rate limited after retries; try again shortly.")
        except openai.APIStatusError as e:
            sys.exit(f"API error {e.status_code}: {e.message}")
        except openai.APIConnectionError:
            sys.exit(_connection_hint(provider, base_url))

        msg = resp.choices[0].message
        if (msg.content or "").strip():
            console.agent_text(msg.content.strip())
        calls = msg.tool_calls or []
        if not calls:
            return
        messages.append({"role": "assistant", "content": msg.content or "",
                         "tool_calls": [{"id": c.id, "type": "function",
                                         "function": {"name": c.function.name,
                                                      "arguments": c.function.arguments}}
                                        for c in calls]})
        for c in calls:
            try:
                args = json.loads(c.function.arguments or "{}")
                if not isinstance(args, dict):
                    raise ValueError("arguments must be a JSON object")
                res = _execute(tools, c.id, c.function.name, args)
                content = res["content"]
            except ValueError as e:
                content = f"invalid arguments for {c.function.name}: {e}"
                console.tool_error(content)
            tool_msg = {"role": "tool", "tool_call_id": c.id, "content": content}
            if provider == "mistral":
                tool_msg["name"] = c.function.name
            messages.append(tool_msg)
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
    add_provider_args(ap)
    args = ap.parse_args()

    tools = BlindTools()
    print(f"compute backend: {tools.be.name}; secret key present: {tools.be.secret_key_present()}")
    if args.scripted:
        print(f"question (scripted plan): {SCENARIOS[args.scenario]}")
        run_scripted(tools, args.scenario)
    else:
        question = args.question or SCENARIOS[args.scenario]
        print(f"question: {question}")
        run_llm(question, tools, provider=args.provider, model=args.model,
                base_url=args.base_url, api_key_env=args.api_key_env)
    print("\nNext: the data owner runs `pixi run reveal` to decide what gets decrypted.")


if __name__ == "__main__":
    main()
