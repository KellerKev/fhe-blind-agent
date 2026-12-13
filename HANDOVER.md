# Handover: fhe-blind-agent

Status on 2026-12-13: **runs end to end** on macOS (Apple M4, osx-arm64) with Pyfhel 3.5.0, with **exact** results.

The first version used CKKS and the owner's reveal was off by up to 0.39 EUR on a 47,000 EUR total. For payroll that is not acceptable, so `blind/backend.py` now uses **BFV** (exact integers) and no longer shares code with `fhe-tiny-lm`:

- columns are encrypted as integers in fixed units (tenths of an hour, cents, whole euros; `owner.DENOMINATORS`);
- every handle stores a plaintext `denom` (constants become fractions, means divide by the public group size) and a worst-case `bound` from the published column limits (`owner.LIMITS`);
- `tools._check_range` refuses any step whose bound exceeds (t−1)/2, so BFV can never wrap silently;
- the owner compares the decrypted fraction with an exact `Fraction` recomputation and prints `(identical)`;
- rotation keys only for the steps a sum needs (1, 2, 4 … < rows): 115 MB instead of 428 MB.

Parameters: n = 16384, `t_bits = 50` (t ≈ 1.1e15), depth 4. Measured noise budget after four ciphertext multiplications: 80 bits. `t_bits = 58` fails at that depth.

## What was checked

| Item | State |
|---|---|
| `pixi install` | works; on macOS needs `MACOSX_DEPLOYMENT_TARGET=13.0` (same as fhe-tiny-lm) |
| `make-data`, `selftest-plain`, `selftest` | all checks pass, including the four policy checks |
| `init`, `agent-scripted`, `reveal --yes` | work; every revealed value identical to the exact plaintext recomputation |
| Range guard and deepest chain | selftest: a possible overflow is refused before computing; four multiplications decrypt exactly |
| `agent-ollama` with `qwen4:35b-a3b` | plans the default question and a second one (means, filtered sums, add) within the budget; all reveals identical |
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
- **Magnitudes:** the exact range is ±(t−1)/2 ≈ ±5.6e14 in internal units. Bounds are worst cases from the column limits, so raising a limit in `owner.LIMITS` shrinks what the agent may compute.
- **Sums** use log₂(rows) rotations and need zeros beyond the last row, which the owner's encryption guarantees.
- **Policies** live in `tools.py`: `MIN_GROUP`, no row selection, no vector reveals.

## Ideas for the real demo

- Split processes for real: the owner on a laptop, tools plus agent on the server, with `store/` synced. Only `owner_keys/` must never move.
- Expose the tools as an MCP server, so any MCP-capable agent can use them. A gateway in front could then log every call while the values stay unreadable.
- Show the "differencing" risk on purpose: ask for Sales with and without a small subgroup, and let the owner refuse.

## Related

- Companion repo: `fhe-tiny-lm` (a tiny language model running on encrypted input).
- Background: the Snowflake + Pyfhel post on kevinkeller.org (13 November 2026).
