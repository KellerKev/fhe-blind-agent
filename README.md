# fhe-blind-agent

**An AI agent that answers questions about data it can never read.**

Ask "what does the Sales team cost per week, in euros?" An agent plans the calculation and runs it through tools on an encrypted payroll table. Every tool hands back a sealed result, never a number. The agent finishes by asking the data owner to open the final answer, and only the owner, who holds the key, can.

```text
[tool] multiply({"a": "hours", "b": "hourly_rate_usd"})
   -> {"handle": "h1", "kind": "vector", "recipe": "(hours * hourly_rate_usd)", "levels_left": 3}
[tool] filter_department({"source": "h1", "department": "Sales"})
   -> {"handle": "h3", "kind": "vector", "recipe": "(hours * hourly_rate_usd) where department = Sales", "levels_left": 2}
[tool] scale({"source": "h3", "factor": 0.92, "note": "USD to EUR"})
   -> {"handle": "h4", ...}
[tool] sum({"source": "h4"})
   -> {"handle": "h5", "kind": "scalar", ...}
[tool] request_reveal({"handle": "h5", "label": "Total weekly labour cost of Sales in EUR"})
   -> {"queued": true, "message": "Queued for the data owner. You will not see the value."}
```

Then the owner reviews the request:

```text
h5: Total weekly labour cost of Sales department in EUR
  recipe: sum((hours * hourly_rate_usd) where department = Sales * 0.92 [USD to EUR])
  decrypted:               46,995.1425
  plaintext recomputation: 46,994.7574
```

## Why it matters

Agents are useful because they plan and act. They are risky because they see everything they touch. Here the two come apart:

- **The agent does the reasoning:** which columns, which order, which conversions.
- **The data stays sealed:** values are encrypted with homomorphic encryption (CKKS), so the agent and the compute side only ever handle ciphertext.
- **The tools are the policy:** there is no tool that picks out one person, groups smaller than 5 are refused, and per-person values can be computed on but never revealed.
- **The owner has the last word:** each reveal request arrives with the full recipe of how the number was made.

Ask the agent for one employee's hourly rate and it has no way to get it. It works out what it can (department averages) and explains where it hit the limit.

## How it works

```mermaid
flowchart LR
    O[Data owner<br/>secret key] -- encrypted columns<br/>+ public keys --> S[(Store)]
    A[Agent<br/>Claude or a local model] -- tool calls --> T[Blind tools<br/>public keys only]
    T <--> S
    T -- handle + recipe<br/>never a value --> A
    A -- request_reveal --> Q[Reveal queue]
    Q --> O
    O -- decrypts what it approves --> R[Answer]
```

| Tool | What it does | Uses a level |
|---|---|---|
| `describe_dataset` | columns, departments, row count, level budget | no |
| `multiply` | per-person product of two columns (hours × rate) | yes |
| `add` | add two vectors or two scalars | no |
| `scale` | multiply by a known constant (exchange rate) | yes |
| `filter_department` | keep one department; refused under 5 people | yes |
| `sum` | add a vector up into one scalar | no |
| `mean` | average over a department or everyone | yes |
| `request_reveal` | queue a scalar for the owner's decision | no |

CKKS without bootstrapping allows a fixed number of multiplications, four here. The agent is told the budget and has to plan around it, which makes a nice visible constraint: run out and the tool answers with an error asking for a different order of steps.

## Quick start

Requires [pixi](https://pixi.sh). The first install compiles Pyfhel 3.5.0 together with Microsoft SEAL, which takes a few minutes.

```bash
pixi install               # on macOS: MACOSX_DEPLOYMENT_TARGET=13.0 pixi install (see below)
pixi run make-data         # synthetic payroll table, 100 rows, no real people
pixi run selftest-plain    # logic check, no encryption involved
pixi run selftest          # the same with real encryption

pixi run init              # owner: create keys, encrypt the table into store/
pixi run agent-scripted    # a fixed plan, no model involved
pixi run reveal            # owner: see each recipe, decide, compare with plaintext
```

### With Claude

```bash
ant auth login             # or set ANTHROPIC_API_KEY
pixi run agent
pixi run agent -- "Average hourly rate in Engineering versus Support?"
```

The agent uses Claude Opus 5.5 through the Messages API with its own tool loop, because the tools have to run next to the encrypted data. If a request is declined by a safety classifier, the API retries it on a fallback model.

### With a local model (Ollama)

```bash
ollama pull qwen4:35b-a3b
pixi run agent-ollama
pixi run agent-ollama -- "Average bonus in Sales versus Finance?"
OLLAMA_MODEL=some-other-model pixi run agent-ollama
```

This uses Ollama's Anthropic-compatible endpoint, so the code path is the same. Set `OLLAMA_HOST` if Ollama is not on `localhost:11434`. Any local model with reliable tool calling works; `qwen4:35b-a3b` plans the default question correctly in about 20 seconds on an Apple M4.

**macOS:** Pyfhel has no prebuilt wheels, so it is compiled locally. On recent macOS versions the compiled wheel is tagged with the running OS version, which pixi then refuses to install. Setting `MACOSX_DEPLOYMENT_TARGET=13.0` for the install fixes this. Linux needs nothing extra.

## What each side holds

| | Secret key | Encrypted columns | Plaintext columns | Can read values |
|---|---|---|---|---|
| Data owner | yes | yes | yes | yes |
| Blind tools (compute) | **no** | yes | department, employee ID | no |
| Agent | no | no, only handles | department counts via `describe_dataset` | no |

The compute side checks on start-up that it holds no secret key. The key lives in `owner_keys/`, which is never committed and never needs to leave the owner's machine.

## Measured

Apple M4, macOS, CKKS with n = 16384 (8192 slots), scale 2^40, four 40-bit levels, 100 rows:

| | |
|---|---|
| One encrypted column | 1.05 MB |
| Public key | 1.3 MB |
| Relinearisation key | 6.6 MB |
| Rotation keys | 172 MB |
| Relative error after three multiplications | about 1 in 100,000 |

## Limits

This is a teaching demo, not a security product.

- **Plaintext metadata:** departments and row counts are visible to the compute side, as in many real deployments.
- **Correctness:** a dishonest compute server could return a wrong ciphertext. The owner's plaintext recomputation catches this only because the owner also has the plaintext.
- **Reveals carry risk:** a clever sequence of approved reveals could narrow down individual values (for example, Sales with and without one person). The group-size rule and the owner's review reduce this but do not prevent it.
- **Approximate:** CKKS results are close but not exact, roughly the fifth significant digit (0.39 EUR on a total of about 47,000).
- **No review:** the parameters (n = 16384, 4 × 40-bit levels, SEAL's 128-bit security defaults) have not been reviewed by a cryptographer.

## Layout

```
blind/backend.py    Pyfhel CKKS backend + a plain numpy stand-in with the same interface
blind/tools.py      the blind tools, their schemas, the policy rules
blind/agent.py      the agent loop (Claude API or local Ollama) and the scripted plan
blind/owner.py      key generation, encryption, reveal decisions
blind/store.py      file layout and who may load what
blind/make_data.py  synthetic payroll table
blind/selftest.py   end-to-end check without a model call
```

## Related

[fhe-tiny-lm](https://github.com/KellerKev/fhe-tiny-lm): a tiny language model that autocompletes names from encrypted input.

## License

[MIT](LICENSE)

## Contact

[kevinkeller.org/contact](https://kevinkeller.org/contact)
