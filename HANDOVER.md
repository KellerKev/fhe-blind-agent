# Handover: fhe-blind-agent

Status on 2026-12-13: **runs end to end** on macOS (Apple M4, osx-arm64) with Pyfhel 3.5.0. The main scenario is an EU pay-transparency report, with exact results and an auditor against singling people out. `pixi run demo` is the five-act presentation.

## History in brief

1. **First version:** CKKS on a 100-row payroll. Reveals were off by up to 0.39 EUR on 47,000 EUR, which is not acceptable for payroll.
2. **BFV, exact integers** (see *Exactness* below). Every reveal is identical to an exact recomputation.
3. **Pay-transparency scenario:** 200 synthetic employees with job level and gender, group filters, the reveal auditor, the HTML report, and the narrated demo.

## What was checked

| Item | State |
|---|---|
| `pixi install` | works; on macOS needs `MACOSX_DEPLOYMENT_TARGET=13.0` (same as fhe-tiny-lm) |
| `selftest-plain`, `selftest` | all checks pass (24 reveal requests, 18 revealed exactly, 6 refused; about 4 s encrypted) |
| `demo` (scripted) and `demo-live` (`qwen4:35b-a3b`) | five acts complete; 15 figures exact, 3 attacks refused; report written |
| Live agent on the pay-transparency question | plans all 14 figures within the budget in about a minute; all identical |
| Live model as red team (`--live-attack`) | varies by run: sometimes it declines outright, sometimes it tries differencing or a subtraction inside one reveal; every attempt was flagged |
| Report rendering | checked in light and dark mode (headless Chrome screenshots) |
| `agent` with Claude Opus 5.5 | **not run yet** (no API credentials on this machine) |
| Linux build | not tried yet |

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
- `reveal --yes` approves unflagged requests and refuses flagged ones. Interactive `reveal` asks, defaulting to no.

**Report (`report.py`)**
- It recognises "mean of a column over a group" from the recipe tree, never from the agent's labels.
- Gap = (men − women) / men, and the 5% flag applies to job levels, the categories of workers, not to the company-wide figure.
- The median gap and quartiles are listed as not computable under encryption.
- Chart colours were validated with the dataviz palette script. The status orange needs its icon and label in light mode, which it has.

## Running

- **Demo:** `pixi run demo` (pauses between acts in a terminal; `--fast`, `--open`, `--provider ollama|claude`, `--live-attack`). Act 3 uses the scripted hostile client by default, because live models often refuse to attack.
- **Claude:** `ant auth login` or `ANTHROPIC_API_KEY`, then `pixi run agent`.
- **Local:** `pixi run agent-ollama`, via Ollama's Anthropic-compatible endpoint. `OLLAMA_MODEL` and `OLLAMA_HOST` override the defaults.
- **Reset:** `pixi run init --force` resets `store/` (handles and reveal queue); the demo does this itself.

## Details worth knowing

- **Agent API:** Claude Opus 5.5 (`claude-opus-5-5`) through the Messages API with a manual tool loop. Effort is `medium`, set explicitly. Server-side refusal fallback is on (`fallbacks="default"`). Tools use `strict: true`.
- **Levels and serialisation:** Pyfhel keeps the level counter only in Python, so `backend.py` stores it as the first byte of each serialised ciphertext.
- **Synthetic data:** `make_data.HEADCOUNT` fixes the exact group sizes, including Finance leads at 5 men and 1 woman, and 3 people with gender X. Changing it changes what the demo can show.
- **Magnitudes:** bounds are worst cases from `owner.LIMITS`. Raising a limit shrinks what the agent may compute.

## Ideas

- Split processes for real: HR on a laptop, tools plus agent on a server, with `store/` synced. Only `owner_keys/` must never move.
- Expose the tools as an MCP server, so any MCP-capable agent can use them.
- Cross-company salary benchmarking needs threshold or multi-key encryption, so that no single party can decrypt.
- Add differential privacy (noise on revealed aggregates) as a second layer beyond the auditor's exact-isolation check.

## Related

- Companion repo: `fhe-tiny-lm` (a tiny language model running on encrypted input).
- Background: the Snowflake + Pyfhel post on kevinkeller.org (13 November 2026).
