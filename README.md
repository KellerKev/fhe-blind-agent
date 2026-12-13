# fhe-blind-agent

**An AI agent that answers questions about data it can never read.**

Ask "what does the Sales team cost per week, in euros?" An agent plans the calculation and runs it through tools on an encrypted payroll table. Every tool hands back a sealed result, never a number. The agent finishes by asking the data owner to open the final answer. Only the owner, who holds the key, can.

## Why it matters

Agents are useful because they plan and act. They are risky because they see everything they touch. Here the two come apart:

- **The agent does the reasoning:** which columns, which order, which conversions.
- **The data stays sealed:** values are encrypted with homomorphic encryption (CKKS), so the agent and the compute server only ever handle ciphertext.
- **The tools are the policy:** there is no tool to pick out one person, small groups are refused, and per-person values can be computed on but never revealed.
- **The owner has the last word:** each reveal request arrives with the full recipe of how the number was made.

## How it works

```mermaid
flowchart LR
    O[Data owner<br/>secret key] -- encrypted columns<br/>+ public keys --> S[(Store)]
    A[Agent<br/>Claude] -- tool calls --> T[Blind tools<br/>public keys only]
    T <--> S
    T -- handle + recipe<br/>never a value --> A
    A -- request_reveal --> Q[Reveal queue]
    Q --> O
    O -- decrypts what it approves --> R[Answer]
```

A tool result looks like this:

```json
{"handle": "h4", "kind": "scalar", "levels_left": 1,
 "recipe": "sum((hours where department = Sales * hourly_rate_usd)) * 0.92 [USD to EUR]"}
```

| Tool | What it does | Uses a level |
|---|---|---|
| `describe_dataset` | columns, departments, row count, budget | no |
| `multiply` | per-person product of two columns (hours × rate) | yes |
| `add` | add two vectors or two scalars | no |
| `scale` | multiply by a known constant (exchange rate) | yes |
| `filter_department` | keep one department, refused under 5 people | yes |
| `sum` | add up a vector into one scalar | no |
| `mean` | average over a department or everyone | yes |
| `request_reveal` | queue a scalar for the owner's decision | no |

CKKS without bootstrapping allows a fixed number of multiplications (four here). The agent is told the budget and has to plan around it, which makes a nice visible constraint.

## Quick start

Requires [pixi](https://pixi.sh). The first install compiles Pyfhel and Microsoft SEAL, which takes several minutes.

```bash
pixi install
pixi run make-data         # synthetic payroll table, 100 rows, no real people
pixi run selftest-plain    # logic check, no encryption involved
pixi run selftest          # the same with real encryption

pixi run init              # owner: create keys, encrypt the table into store/
ant auth login             # or set ANTHROPIC_API_KEY
pixi run agent             # the agent works blind on the default question
pixi run agent -- "Average hourly rate in Engineering versus Support?"
pixi run reveal            # owner: see each recipe, decide, compare with plaintext
```

`pixi run agent-scripted` runs a fixed plan with no model call, which is useful offline.

## What each side holds

| | Secret key | Encrypted columns | Plaintext columns | Can read values |
|---|---|---|---|---|
| Data owner | yes | yes | yes | yes |
| Blind tools (compute) | **no** | yes | department, employee ID | no |
| Agent | no | no, only handles | department counts via `describe_dataset` | no |

The compute side checks on start-up that it holds no secret key.

## Limits

This is a teaching demo, not a security product.

- **Plaintext metadata:** departments and row counts are visible to the compute side, as in many real deployments.
- **Correctness:** a dishonest compute server could return a wrong ciphertext. The owner's plaintext recomputation catches this only because the owner also has the plaintext.
- **Reveals carry risk:** a clever sequence of approved reveals could narrow down individual values (for example, Sales with and without one person). The group-size rule and the owner's review reduce this but do not prevent it.
- **Approximate:** CKKS results differ from exact values in the fourth decimal place or beyond.
- **No review:** the parameters (n = 16384, 4 × 40-bit levels, SEAL's 128-bit defaults) have not been reviewed by a cryptographer.

## Layout

```
blind/backend.py    Pyfhel CKKS backend + a plain numpy stand-in with the same interface
blind/tools.py      the blind tools, their schemas, the policy rules
blind/agent.py      the agent loop (Claude API, manual tool loop) and the scripted plan
blind/owner.py      key generation, encryption, reveal decisions
blind/store.py      file layout and who may load what
blind/make_data.py  synthetic payroll table
blind/selftest.py   end-to-end check without a model call
```

## Contact

[kevinkeller.org/contact](https://kevinkeller.org/contact)
