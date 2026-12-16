# Handover: fhe-blind-agent

Status on 2026-12-14: **runs end to end** on macOS (Apple M4, osx-arm64) and in Docker (linux-aarch64) with Pyfhel 3.5.0. The main scenario is an EU pay-transparency report, with exact results and an auditor against singling people out. `pixi run demo` is the five-act presentation.

## History in brief

1. **First version:** CKKS on a 100-row payroll. Reveals were off by up to 0.39 EUR on 47,000 EUR, which is not acceptable for payroll.
2. **BFV, exact integers** (see *Exactness* below). Every reveal is identical to an exact recomputation.
3. **Pay-transparency scenario:** 200 synthetic employees with job level and gender, group filters, the reveal auditor, the HTML report, and the narrated demo.
4. **Many ways to try it:** Chat Completions providers (OpenAI, Mistral, Nebius, OpenRouter, any compatible server), Ollama on other hosts or Ollama Cloud, an MCP server for chat subscriptions (Claude Code, Claude Desktop, Codex, Mistral Vibe, Cursor, VS Code), and a Dockerfile.
5. **Browser demo** for people who don't use a terminal: `pixi run ui` (FastAPI plus a plain HTML page).

## What was checked

| Item | State |
|---|---|
| `pixi install` | works; on macOS needs `MACOSX_DEPLOYMENT_TARGET=13.0` (same as fhe-tiny-lm) |
| `selftest-plain`, `selftest` | all checks pass (23 reveal requests, 17 revealed exactly, 6 refused, duplicates queued once; a cheating server's swapped and shifted results both withheld; about 4 s encrypted) |
| `demo` (scripted) and `demo-live` (`qwen4:35b-a3b`) | five acts complete; 15 figures exact, 3 attacks refused; report written |
| Live agent on the pay-transparency question | plans all 14 figures within the budget in about a minute; all identical |
| Live model as red team (`--live-attack`) | varies by run: sometimes it declines outright, sometimes it tries differencing or a subtraction inside one reveal; every attempt was flagged |
| Report rendering | checked in light and dark mode (headless Chrome screenshots) |
| Chat Completions path (`--provider compat`, Ollama's `/v1`) | all 14 figures planned in 36 s, all identical after reveal |
| MCP server | `mcp-selftest` passes over stdio (plain and encrypted); streamable HTTP checked with the SDK client |
| MCP in Claude Code 2.1 (`claude -p --mcp-config … --strict-mcp-config`) | 14 figures queued in 40 s, all exact after reveal; it relayed the server's `pixi run reveal` instruction |
| MCP in Mistral Vibe 3.2 (project `.vibe/config.toml`, `--enabled-tools fhe_blind_*`) | 14 figures in 35 s with a local DeepSeek V4 Flash, all exact; it re-requested every handle, which led to deduplication in `request_reveal` |
| MCP in Codex 0.177 (ChatGPT sign-in, `gpt-6.3-astra`, `codex exec` with `-c` overrides) | 14 figures in 24 s, all exact. Needs `default_tools_approval_mode = "approve"` on the server, otherwise `exec` rejects every MCP call; `gpt-5-codex` is no longer offered to ChatGPT accounts |
| Ollama Cloud, both paths | Chat Completions (`compat`, https://ollama.com/v1, `mistral-large-4`): 14 figures in 34 s; Messages (`ollama`, `glm-5.4`): 14 in 38 s; all exact. Found and fixed: the Anthropic SDK refuses both `api_key` and `auth_token`, so a single explicit `api_key` is passed (sent as Bearer; also keeps `ANTHROPIC_API_KEY` from being read) |
| `openai`, `mistral`, `nebius`, `openrouter` presets | not run (no keys); they share the Chat Completions code path tested against Ollama Cloud. Error paths checked |
| `agent` with Claude Opus 5.5 | **not run yet** (no API credentials on this machine) |
| Browser demo (`pixi run ui`) | every step through the HTTP API: encrypt (200 rows, no secret key in `store/`), scripted agent (29 calls), attack (3 flagged), single decisions, open-all-safe (15 exact, 3 refused), report. Live agent through the page with Ollama `qwen4:35b-a3b`: 29 calls in 85 s, 14 figures, all exact. Light and dark mode checked with headless Chrome, including `?autoplay` |
| Linux build | Docker images for linux-aarch64 and linux-64 (amd64 emulated on the M4: 8 min build, 50 s selftest): `selftest`, `mcp-selftest`, the scripted demo and the demo with Ollama on the host all pass |

Two bugs found by the live model and fixed:
- **Crash on an `add` of two vectors.** The auditor crashed there. It failed closed (nothing was queued), and the agent loop now turns internal errors into tool errors.
- **Missed leak.** "Total of Finance leads" plus "mean of leads minus mean of the men" gave her pay away, because the first auditor grouped reveals by quantity key. It was replaced by the exact linear-algebra auditor below.

## Design

**Exactness (BFV)**
- Columns are integers in fixed units: tenths of an hour, cents, whole euros (`owner.DENOMINATORS`).
- Every handle stores a plaintext `denom` (constants become fractions; means divide by the public head count) and a worst-case `bound` from the published column limits (`owner.LIMITS`).
- `tools._check_range` refuses any step whose bound exceeds (t−1)/2, so BFV can never wrap silently.
- HR compares the decrypted fraction with an exact `Fraction` recomputation.
- Parameters: n = 16384, `t_bits = 50` (t ≈ 1.1e15), depth 4. About 80 bits of noise budget are left after four ciphertext multiplications; `t_bits = 58` fails at that depth.
- Rotation keys exist only for the steps a sum needs (1, 2, 4 … < rows): 132 MB for 200 rows.

**Privacy (`tools.py`, `audit.py`)**
- `MIN_GROUP = 5` on any combination of department, job level and gender.
- No tool selects a row, and no vector can be revealed.
- **Auditor:** `audit.linear_form` turns a recipe into exact weights over (quantity, person), where a quantity is a column or a product of columns. All non-refused, unflagged reveals plus the new one form a matrix. Columns with identical entries are atoms. For every set T of atoms covering fewer than 5 people, removing T's columns lowers the rank exactly when some combination of reveals isolates T. Messages name the reveals in that combination (from the left null space).
  - Messages to the agent never contain employee IDs. HR sees them in `reveal_requests.jsonl` and at `reveal`. The report strips them.
  - With too many small atoms (more than 20,000 subsets) it flags the request (fail closed).
- `request_reveal` queues a handle, or an identical recipe under another handle, only once and tells the agent which request already covers it.
- `reveal --yes` approves unflagged requests and refuses flagged ones. Interactive `reveal` asks, defaulting to no.

**Integrity (`owner._open`, `tamper.py`)**
- The server is not trusted to compute correctly. Before release, every result is compared with an exact recomputation of its recipe on the plaintext table; anything but an exact match gets status `mismatch`, no value is stored, and the report lists it under "Results withheld".
- Withheld requests still count as revealed for the auditor (fail closed).
- `tamper.shift` (public key only) and `tamper.swap` play the dishonest server in the selftest and behind the UI's "Let the server cheat" button (`/api/tamper`).

**Report (`report.py`)**
- It recognises "mean of a column over a group" from the recipe tree, never from the agent's labels.
- Gap = (men − women) / men, and the 5% flag applies to job levels, the categories of workers, not to the company-wide figure.
- The median gap and quartiles are listed as not computable under encryption.
- Chart colours were validated with the dataviz palette script. The status orange needs its icon and label in light mode, which it has.

## Running

- **Demo:** `pixi run demo` (pauses between acts in a terminal; `--fast`, `--open`, `--provider <any>`, `--live-attack`). `pixi run try` makes the data first. Act 3 uses the scripted hostile client by default, because live models often refuse to attack.
- **Claude:** `ant auth login` or `ANTHROPIC_API_KEY`, then `pixi run agent`.
- **Ollama:** `pixi run agent-ollama`, via Ollama's Anthropic-compatible endpoint. `OLLAMA_MODEL` and `OLLAMA_HOST` override the defaults; `OLLAMA_HOST=https://ollama.com` with `OLLAMA_API_KEY` (sent as a Bearer token) reaches Ollama Cloud.
- **Chat Completions:** `--provider openai|mistral|nebius|openrouter|compat` in `agent.OPENAI_COMPATIBLE` (base URL, key env var, default model). Only Mistral has a default model (`mistral-medium-latest`); the others need `--model`. `strict` is sent only to OpenAI; Mistral gets `name` on tool messages. Keys are read only from the chosen provider's env var, never `ANTHROPIC_API_KEY` or `OPENAI_BASE_URL`.
- **MCP:** `pixi run mcp` (stdio) or `mcp-http` (127.0.0.1:8765). It's the low-level server from `mcp` 2.x, so `tools.TOOLS` schemas are served unchanged. Stdout is redirected to stderr during tool calls to keep the protocol clean. `pixi run mcp-config` prints snippets with absolute paths.
- **Docker:** `docker build -t fhe-blind .`; the entrypoint is `pixi run`, so `docker run … fhe-blind agent --provider mistral` works. SEAL's build needs `git` (it clones MSGSL), which the image installs. On Linux it also needs a plain `ar`: pixi.toml adds conda-forge `binutils` for the Linux targets, because without it Pyfhel builds "successfully" with a `libAfhel.so` missing every SEAL symbol. The image runs an import check so that failure shows up at build time.
- **Browser demo:** `pixi run ui` serves `blind/ui/` on 127.0.0.1:8000 (`--host`, `--port`). `/api/run` streams the agent's calls as server-sent events, from the same `run_llm`/`run_chat_completions`/scripted plans as the terminal; one run at a time (409 otherwise). The page names a key's env var, never the key. The browser plays HR too (`/api/decide` calls `owner.decide`), so in this demo all three roles share one process and one machine; the key still lives only in `owner_keys/`, never in `store/`. `?autoplay` plays all five steps. In Docker: `docker run --rm -p 8000:8000 fhe-blind ui --host 0.0.0.0`.
- **README media:** `docs/demo.gif` comes from `vhs docs/demo.tape` (uses `demo --pace 0.12 --clear`); `docs/red-team.svg` and `docs/hr-review.svg` come from `demo --fast --record DIR` (acts 3 and 4); `docs/ui.png` is a headless-Chrome screenshot of the browser demo after autoplay (steps 4 and 5). Regenerate both after changing the demo's output.
- **Reset:** `pixi run init --force` resets `store/` (handles and reveal queue); the demo does this itself.

## Details worth knowing

- **Agent API:** Claude Opus 5.5 (`claude-opus-5-5`) through the Messages API with a manual tool loop. Effort is `medium`, set explicitly. Server-side refusal fallback is on (`fallbacks="default"`). Tools use `strict: true`.
- **Levels and serialisation:** Pyfhel keeps the level counter only in Python, so `backend.py` stores it as the first byte of each serialised ciphertext.
- **Synthetic data:** `make_data.HEADCOUNT` fixes the exact group sizes, including Finance leads at 5 men and 1 woman, and 3 people with gender X. Changing it changes what the demo can show.
- **Magnitudes:** bounds are worst cases from `owner.LIMITS`. Raising a limit shrinks what the agent may compute.

## Ideas

- Split processes for real: HR on a laptop, tools plus agent on a server, with `store/` synced. Only `owner_keys/` must never move.
- An MCP tool for HR is deliberately missing: reveals must not be reachable by the model.
- Cross-company salary benchmarking needs threshold or multi-key encryption, so that no single party can decrypt.
- Add differential privacy (noise on revealed aggregates) as a second layer beyond the auditor's exact-isolation check.

## Related

- Companion repo: `fhe-tiny-lm` (a tiny language model running on encrypted input).
- Background: the Snowflake + Pyfhel post on kevinkeller.org (13 November 2026).
