# Handover: fhe-blind-agent

Status on 2026-12-13: **runs end to end** on macOS (Apple M4, osx-arm64) with Pyfhel 3.5.0. The only code change was adding a local-model option to the agent.

`blind/backend.py` is the same file as in `fhe-tiny-lm` except `DEFAULT_DEPTH = 4`. A fix in one probably belongs in both.

## What was checked

| Item | State |
|---|---|
| `pixi install` | works; on macOS needs `MACOSX_DEPLOYMENT_TARGET=13.0` (same as fhe-tiny-lm) |
| `make-data`, `selftest-plain`, `selftest` | all checks pass, including the four policy checks |
| `init`, `agent-scripted`, `reveal --yes` | work; relative error 8e-6 (Sales cost) and 1.4e-6 (mean bonus) |
| `agent-ollama` with `qwen4:35b-a3b` | plans the default question within the budget (3 of 4 levels) in ~23 s; both reveals match the plaintext |
| Privacy probe ("hourly rate of employee E007") | the local agent computes only department averages and reports the limit |
| `agent` with Claude Opus 5.5 | **not run yet** (no API credentials on this machine) |
| Linux build | not tried yet |

## Running the agent

- Claude: `ant auth login` or `ANTHROPIC_API_KEY`, then `pixi run agent`.
- Local: `pixi run agent-ollama` (or `--provider ollama`, `BLIND_PROVIDER=ollama`). Uses Ollama's Anthropic-compatible `/v1/messages` endpoint with the same SDK and tool loop; the Claude-only options (fallbacks, effort) are left out. `OLLAMA_MODEL` and `OLLAMA_HOST` override the defaults.
- `pixi run init --force` resets `store/` (handles and reveal requests) before a fresh demo.

## Details worth knowing

- **Agent API:** Claude Opus 5.5 (`claude-opus-5-5`) through the Messages API with a manual tool loop. Effort is set to `medium` (this model's default, set explicitly). Server-side refusal fallback is on (`fallbacks="default"`). Tools use `strict: true`.
- **Levels and serialisation:** Pyfhel keeps the level counter only in Python, so `backend.py` stores it as the first byte of each serialised ciphertext. Handles survive between tool calls and processes because of this.
- **Magnitudes:** at the last level only the 60-bit base prime remains, so `value × 2^40` must stay well below 2^59. Values up to about 100,000 are fine. Larger tables or currencies need scaling (or a 50-bit base and 30-bit levels).
- **Sums** use log₂(rows) rotations and need zeros beyond the last row, which the owner's encryption guarantees.
- **Policies** live in `tools.py`: `MIN_GROUP`, no row selection, no vector reveals.

## Ideas for the real demo

- Split processes for real: the owner on a laptop, tools plus agent on the server, with `store/` synced. Only `owner_keys/` must never move.
- Expose the tools as an MCP server, so any MCP-capable agent can use them. A gateway in front could then log every call while the values stay unreadable.
- Show the "differencing" risk on purpose: ask for Sales with and without a small subgroup, and let the owner refuse.
- BFV for exact integer columns (bonus in whole euros), as in the Snowflake post.

## Related

- Companion repo: `fhe-tiny-lm` (a tiny language model running on encrypted input).
- Background: the Snowflake + Pyfhel post on kevinkeller.org (13 November 2026).
