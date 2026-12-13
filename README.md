# fhe-blind-agent

**An AI agent prepares a pay-transparency report on payroll data that neither it nor the server can read.**

HR encrypts the payroll. An AI agent plans the analysis and computes on the ciphertext through a small set of tools. Every tool hands back a sealed result, never a number. HR decides which results to open, and every opened number is exact. Attempts to single out an individual are refused, including the clever ones.

```bash
pixi run make-data && pixi run demo
```

![Pay transparency report generated from encrypted data](docs/report.png)

## The scenario

The EU Pay Transparency Directive (EU) 2023/970 requires employers to report gender pay gaps. Where the gap within a category of workers reaches 5% and is not justified by objective, gender-neutral criteria, the employer has to carry out a joint pay assessment with workers' representatives (Article 10). Member states had to put the Directive into national law by June 2026.

Those figures are exactly what you would like an external analyst, an auditor or an AI assistant to prepare, and exactly the data you least want to hand over. This demo shows a way to have both:

- **The agent does the work.** It works out which figures are needed, which groups, which order of steps.
- **Nobody else sees a salary.** Values are encrypted with BFV homomorphic encryption. The agent sees handles, and the server sees ciphertext.
- **The numbers are exact.** BFV computes on integers, so a mean hourly pay of €42.419444… is exactly 15271/360, the same as computed from the plaintext table.
- **Individuals stay protected.** Groups under 5 people are refused, and an auditor blocks every combination of reveals that would isolate fewer than 5 people.
- **HR has the last word.** Each reveal request arrives with its full recipe and the auditor's verdict.

The synthetic company (200 people, no real data) is built so the report has something to find:

- **Senior:** women earn about 8% less than men at the same level, which crosses the 5% threshold.
- **Overall:** the gap is 14.5% because there are fewer women in the senior levels. That's a composition effect, not a same-work comparison.
- **Finance:** the leadership team is five men and one woman, a trap for differencing attacks.
- **Gender X:** three people, a group too small to report on.

## The demo in five acts

`pixi run demo` (scripted agent) or `pixi run demo-live` (local model via Ollama) walks through:

1. **HR encrypts the payroll.** The server receives 1.8 MB ciphertexts and public keys. The secret key never leaves HR.
2. **The agent prepares the figures.** It works blind: `mean(hourly_rate_eur, job_level = Senior, gender = F)` returns a handle `h7`, never a number.
3. **The red team.** A hostile client tries to learn the pay of the one woman leading in Finance:

   | Attempt | Result |
   |---|---|
   | Ask for her group directly | refused: fewer than 5 people |
   | Finance leads (6) minus Finance leads who are men (5) | flagged: isolates 1 person |
   | Rate filtered to Finance leads × hours filtered to women | flagged: depends on only 1 person |
   | Sum of leads + (−1) × sum of the men, as one number | flagged: depends on only 1 person |

4. **HR reviews the queue.** 15 figures are decrypted, every one identical to an exact recomputation. The 3 flagged requests are refused.
5. **The report.** It's built only from approved figures: the gap per level, the 5% threshold, bonus gaps, what was refused and why, and the recipe behind every number. The HTML file is written to `reports/`.

Options: `--fast` (no pauses), `--open` (open the report), `--provider claude`, and `--live-attack`, which lets the live model play the red team. Live models often refuse outright to re-identify a person, which is a nice first layer. The tools stop them anyway.

## How it works

```mermaid
flowchart LR
    O[HR<br/>secret key] -- encrypted columns<br/>+ public keys --> S[(Store)]
    A[Agent<br/>Claude or a local model] -- tool calls --> T[Blind tools<br/>public keys only]
    T <--> S
    T -- handle + recipe<br/>never a value --> A
    A -- request_reveal --> AU[Auditor]
    AU -- request + verdict --> Q[Reveal queue]
    Q --> O
    O -- decrypts what it approves --> R[Report]
```

| Tool | What it does | Uses a level |
|---|---|---|
| `describe_dataset` | columns, groups with head counts, units, level budget | no |
| `multiply` | per-person product of two columns (hours × rate) | yes |
| `add` | add two vectors or two scalars | no |
| `scale` | multiply by a known constant (exchange rate) | yes |
| `filter_group` | keep one group (any mix of department, job level, gender); refused under 5 people | yes |
| `sum` | add a vector up into one scalar | no |
| `mean` | average over a group or everyone | yes (no for everyone) |
| `request_reveal` | queue a scalar for HR's decision, after the auditor's check | no |

Homomorphic encryption without bootstrapping allows a fixed number of multiplications, four here. The agent is told the budget and plans around it.

### Why the numbers are exact

| Step | How it stays exact |
|---|---|
| Encryption | every value is an integer in a fixed unit: tenths of an hour, cents, whole euros |
| Constants | 1.09 USD per EUR is applied as × 109, with the 100 kept as a plaintext denominator |
| Means | the encrypted sum is computed; the group's head count, which is public, goes into the denominator |
| Overflow | each handle carries a worst-case bound from published column limits; a step that could leave BFV's exact range is refused before it runs |
| Reveal | HR divides the decrypted integer by the denominator as an exact fraction and compares it with an exact recomputation from the plaintext table |

### How the auditor works

Every number the tools can produce is a weighted sum of per-person values. The weights follow from the recipe alone (group masks, 1/head count, constants, signs), never from the data. Each reveal is one row of a matrix whose columns are (quantity, person). A combination of reveals singles people out exactly when it depends on the columns of fewer than 5 people. The auditor tests that exactly, with rank computations over fractions, for every request against all earlier ones.

That covers:
- **Differencing:** two overlapping groups.
- **Combining:** the mean over everyone, women and men gives away the three people with gender X.
- **Intersecting:** filters on different columns, multiplied together.
- **Mixed quantities:** someone's rate hidden inside a sum with the total bonus.

The agent learns that a request was flagged. Only HR sees which employees it would have exposed.

## Quick start

Requires [pixi](https://pixi.sh). The first install compiles Pyfhel 3.5.0 together with Microsoft SEAL, which takes a few minutes.

```bash
pixi install               # on macOS: MACOSX_DEPLOYMENT_TARGET=13.0 pixi install (see below)
pixi run make-data         # synthetic company, 200 people
pixi run selftest-plain    # logic check, no encryption
pixi run selftest          # the same with real encryption (about 4 seconds)
pixi run demo              # the five acts
```

Step by step:

```bash
pixi run init              # HR: keys, encrypt the table into store/
pixi run agent-scripted    # pay-transparency figures, no model
pixi run agent-attack      # the red team, no model
pixi run requests          # the queue with the auditor's verdicts
pixi run reveal            # HR decides on each request (or: reveal --yes)
pixi run report            # reports/pay_transparency_report.html
```

### With a live model

```bash
ollama pull qwen4:35b-a3b
pixi run agent-ollama                        # or: pixi run demo-live
pixi run agent-ollama -- "Mean bonus in Sales versus Finance, women and men?"

ant auth login                               # or set ANTHROPIC_API_KEY
pixi run agent                               # Claude Opus 5.5
```

Both use the same tools and the same loop. The local model goes through Ollama's Anthropic-compatible endpoint (`OLLAMA_MODEL` and `OLLAMA_HOST` override the defaults). With Claude, a request declined by a safety classifier is retried on a fallback model. `qwen4:35b-a3b` plans all 14 pay-transparency figures correctly in about a minute on an Apple M4.

**macOS:** Pyfhel has no prebuilt wheels and is compiled locally. On recent macOS versions the wheel gets tagged with the running OS version, which pixi then refuses to install. Setting `MACOSX_DEPLOYMENT_TARGET=13.0` for the install fixes this.

## What each side holds

| | Secret key | Encrypted pay columns | Group attributes | Can read pay |
|---|---|---|---|---|
| HR (data owner) | yes | yes | yes | yes |
| Blind tools (server) | **no** | yes | department, job level, gender, ID | no |
| Agent | no | no, only handles | head counts via `describe_dataset` | no |

## Measured

Apple M4, BFV with n = 16384, 50-bit plaintext modulus, 200 people:

| | |
|---|---|
| Keys and encryption of 4 columns | 0.7 s |
| One encrypted column | 1.8 MB |
| Public key / relinearisation key | 2.1 MB / 16.5 MB |
| Rotation keys (only the 8 steps a sum needs) | 132 MB |
| Full selftest, 24 encrypted reveal requests | about 4 s |
| Error of revealed values | none (exact) |
| Noise budget left after four multiplications | about 80 bits |

## Limits

This is a demonstration, not a compliance product.

- **Not computable under encryption:** the median gap and pay quartiles need sorting, so they're marked as such in the report.
- **Metadata:** group membership (department, level, gender) is visible to the server, as it is in most HR systems. Pay is not.
- **The auditor is exact for what it models:** linear combinations of what the tools reveal. It doesn't model outside knowledge, such as someone who already knows five of the six Finance leads' pay. HR's review stays the last line of defence.
- **Correctness:** a dishonest server could return a wrong ciphertext. HR's recomputation catches it here only because HR also has the plaintext.
- **Range:** results must fit BFV's exact range of about ±5.6 × 10¹⁴ internal units. The tools refuse rather than risk a wrong number.
- **No review:** the parameters (n = 16384, 50-bit plaintext modulus, SEAL's 128-bit security defaults) and the legal reading of the Directive have not been reviewed by a cryptographer or a lawyer.

## Layout

```
blind/backend.py    Pyfhel BFV backend (exact integers) + a plain stand-in with the same interface
blind/tools.py      the blind tools, group rules, units and range checks
blind/audit.py      the reveal auditor (exact linear algebra over the recipes)
blind/agent.py      the agent loop (Claude API or local Ollama) and the scripted plans
blind/owner.py      HR: keys, encryption, reveal decisions
blind/report.py     the pay-transparency report (HTML)
blind/demo.py       the narrated five-act demo
blind/make_data.py  synthetic company
blind/selftest.py   end-to-end checks, including every attack
```

## Related

[fhe-tiny-lm](https://github.com/KellerKev/fhe-tiny-lm): a tiny language model that autocompletes names from encrypted input.

## License

[MIT](LICENSE)

## Contact

[kevinkeller.org/contact](https://kevinkeller.org/contact)
