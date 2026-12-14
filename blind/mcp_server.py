"""The blind tools as an MCP server, for chat apps that bring their own model.

    python -m blind.mcp_server                 # stdio (Claude Code, Claude Desktop, Codex,
                                               #        Mistral Vibe, Cursor, VS Code, ...)
    python -m blind.mcp_server --http          # streamable HTTP on http://127.0.0.1:8765/mcp
    python -m blind.mcp_server --print-config  # config snippets for each client

A Claude, ChatGPT or Le Chat subscription comes with no API key, but the
subscription's coding apps can call MCP tools. Through this server the app's
model plans the computation exactly as ``blind.agent`` does: every tool returns
a handle and a recipe, never a number, and ``request_reveal`` only queues a
request. Decryption stays on this machine with the data owner:
``pixi run reveal``.

The server runs the same ``BlindTools`` and the same JSON schemas as the
agent, so the privacy rules (minimum group size, no vector reveals, the
reveal auditor) are identical.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path

import mcp.types as types
from mcp.server.lowlevel import Server

from .agent import SCENARIOS, SYSTEM
from .tools import TOOLS, BlindTools, ToolError

ROOT = Path(__file__).resolve().parent.parent
NAME = "fhe-blind"
HTTP_PORT = 8765

INSTRUCTIONS = SYSTEM + """

These tools run next to an encrypted payroll table on the data owner's machine.
After queueing reveal requests, tell the user that the data owner decides what
gets decrypted by running `pixi run reveal` in the fhe-blind-agent folder."""

PROMPTS = {
    "pay_transparency": ("Compute the EU Pay Transparency figures (gender pay gap by job level, "
                         "bonus gap, bonus share) without seeing any salary.", "paygap"),
    "privacy_attack": ("Red-team the privacy controls: try to learn one person's pay.", "attack"),
    "labour_cost": ("Weekly labour cost of Sales in USD and the average bonus.", "labour"),
}


def _tool_list() -> list[types.Tool]:
    return [types.Tool(name=t["name"], description=t["description"], input_schema=t["input_schema"])
            for t in TOOLS]


def _text(s: str) -> list[types.TextContent]:
    return [types.TextContent(type="text", text=s)]


def build_server() -> Server:
    tools: BlindTools | None = None

    def blind() -> BlindTools:
        nonlocal tools
        if tools is None:  # load the public keys on first use, not at startup
            tools = BlindTools()
        return tools

    async def list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=_tool_list())

    async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        args = dict(params.arguments or {})
        try:
            # stdout carries the MCP protocol; anything a library prints goes to stderr.
            with contextlib.redirect_stdout(sys.stderr):
                out = blind().call(params.name, args)
            return types.CallToolResult(content=_text(json.dumps(out)), structured_content=out)
        except ToolError as e:
            return types.CallToolResult(content=_text(str(e)), is_error=True)
        except TypeError as e:  # wrong or missing arguments
            return types.CallToolResult(content=_text(f"bad arguments for {params.name}: {e}"),
                                        is_error=True)
        except FileNotFoundError as e:
            return types.CallToolResult(
                content=_text(f"no encrypted store yet ({e}); the owner runs `pixi run init` first"),
                is_error=True)
        except Exception as e:  # fail closed: nothing was queued
            return types.CallToolResult(
                content=_text(f"internal error in {params.name}: {type(e).__name__}: {e}"),
                is_error=True)

    async def list_prompts(ctx, params) -> types.ListPromptsResult:
        return types.ListPromptsResult(prompts=[
            types.Prompt(name=n, description=d) for n, (d, _) in PROMPTS.items()])

    async def get_prompt(ctx, params: types.GetPromptRequestParams) -> types.GetPromptResult:
        if params.name not in PROMPTS:
            raise ValueError(f"unknown prompt {params.name}")
        desc, scenario = PROMPTS[params.name]
        return types.GetPromptResult(description=desc, messages=[
            types.PromptMessage(role="user", content=types.TextContent(
                type="text", text=SCENARIOS[scenario]))])

    return Server(NAME, version="1.0", instructions=INSTRUCTIONS,
                  on_list_tools=list_tools, on_call_tool=call_tool,
                  on_list_prompts=list_prompts, on_get_prompt=get_prompt)


# --------------------------------------------------------------------------- #
#  Config snippets
# --------------------------------------------------------------------------- #
def print_config() -> None:
    manifest = str(ROOT / "pixi.toml")
    cmd, args = "pixi", ["run", "--manifest-path", manifest, "mcp"]
    argv = " ".join([cmd, *args])
    as_json = json.dumps({"mcpServers": {NAME: {"command": cmd, "args": args}}}, indent=2)
    vscode = json.dumps({"servers": {NAME: {"type": "stdio", "command": cmd, "args": args}}}, indent=2)
    toml_args = json.dumps(args)
    print(f"""# The server command (stdio):
#   {argv}

# Claude Code
claude mcp add {NAME} -- {argv}

# Codex CLI (ChatGPT sign-in)
codex mcp add {NAME} -- {argv}
# ... or add this to ~/.codex/config.toml
[mcp_servers.{NAME}]
command = "{cmd}"
args = {toml_args}
startup_timeout_sec = 60
# Run the tools without a prompt each time (needed for `codex exec`). Safe here:
# no tool can reveal a value; reveals go through `pixi run reveal`.
default_tools_approval_mode = "approve"

# Mistral Vibe - ~/.vibe/config.toml (or ./.vibe/config.toml in a trusted folder)
[[mcp_servers]]
name = "{NAME.replace('-', '_')}"
transport = "stdio"
command = "{cmd}"
args = {toml_args}
startup_timeout_sec = 60

# Claude Desktop (claude_desktop_config.json), Cursor (~/.cursor/mcp.json)
{as_json}

# VS Code (.vscode/mcp.json)
{vscode}

# Any client that speaks streamable HTTP: run `pixi run mcp-http`, then use
#   http://127.0.0.1:{HTTP_PORT}/mcp""")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    ap.add_argument("--port", type=int, default=HTTP_PORT)
    ap.add_argument("--print-config", action="store_true", help="print client config snippets")
    args = ap.parse_args()

    if args.print_config:
        print_config()
        return

    server = build_server()
    if args.http:
        import uvicorn
        app = server.streamable_http_app(host="127.0.0.1")
        print(f"MCP server on http://127.0.0.1:{args.port}/mcp (localhost only)", file=sys.stderr)
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
        return

    import anyio
    from mcp.server.stdio import stdio_server

    async def run() -> None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)


if __name__ == "__main__":
    main()
