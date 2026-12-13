# Handover: fhe-blind-agent

Status on 2026-12-13: **code written, never run.** It was prepared on a machine where it was not allowed to run. Only a Python syntax check passed. Expect a short round of fixes on the first run.

## What was checked, what was not

| Item | State |
|---|---|
| Python syntax of all modules | checked (`py_compile`) |
| Pyfhel 3.5.0 method names and signatures used in `backend.py` | checked against the 3.5.0 source archive |
| Pyfhel building on the target machine | **not checked** (no wheels for 3.5.0; it compiles SEAL) |
| `make-data`, `init`, self-tests, agent, reveal | **not run** |
| Agent prompt quality (does Claude plan within the level budget?) | **not tried** |

`blind/backend.py` is the same file as in `fhe-tiny-lm` except `DEFAULT_DEPTH = 4`. A fix in one probably belongs in both.

## First session on the new server

1. `pixi install`. If the Pyfhel build fails: system compiler (`apt install build-essential cmake`), drop `cxx-compiler` from `pixi.toml`, or pin `Pyfhel = "==3.4.3"`.
2. `pixi run make-data`, then `pixi run selftest-plain`. This must pass first: it checks the tool logic, policies and recipes without encryption.
3. `pixi run selftest`, the same with real encryption.
4. `pixi run init`, `pixi run agent-scripted`, `pixi run reveal --yes`.
5. Credentials (`ant auth login` or `ANTHROPIC_API_KEY`), then `pixi run agent` with a few questions. Watch whether it filters before multiplying and stays inside four levels.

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
