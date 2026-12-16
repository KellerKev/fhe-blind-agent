<p align="center"><img src="docs/logo.svg" alt="fhe-blind-agent: an AI analyses your payroll without ever seeing a salary" width="100%"></p>

<p align="center">
<img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"> <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-blue"> <img alt="Encryption: BFV, exact" src="https://img.shields.io/badge/encryption-BFV%2C%20exact-2ea44f"> <img alt="Works with any LLM or MCP client" src="https://img.shields.io/badge/works%20with-any%20LLM%20%C2%B7%20MCP-8250df">
</p>

## In plain words

Imagine every salary in your company sealed in its own locked box. Only HR has the key.

- 🔒 **An assistant can still work with the boxes.** It can say "add these up" or "average those", and it gets back a new locked box. It never opens one.
- 📨 **When it needs a result, it asks HR to open that box.** HR sees exactly how the result was calculated and decides.
- 🚫 **HR never opens a box that would reveal one person's pay.** A built-in check refuses those requests, including clever combinations that would give someone away indirectly.
- ✅ **What comes out is exact.** Not an estimate, not rounded: the same number you would get from the original spreadsheet.

The assistant here is an AI. The locked boxes are real: a kind of encryption called *homomorphic encryption* lets a computer calculate with numbers it cannot read.

## The problem

New EU rules require companies to report their gender pay gap (Directive 2023/970). Someone has to prepare those numbers, and today that means someone sees everybody's salary: an analyst, a consultant, or more and more often an AI tool in the cloud. Each of them sees far more than the report needs.

```mermaid
flowchart LR
    P["📄 Payroll<br/>200 salaries"] --> A["👤 Analyst, consultant<br/>or 🤖 AI tool"]
    A --> R["📊 Pay-gap report"]
    A -.-> E["👀 Every salary<br/>has been seen"]
    classDef bad fill:#fee2e2,stroke:#dc2626,color:#111
    class E bad
```

## The solution

The AI still does the work. It just never sees a salary.

```mermaid
flowchart LR
    P["📄 Payroll"] --> L["🔒 HR locks<br/>every salary"]
    L --> AI["🤖 AI assistant<br/>calculates with<br/>locked numbers"]
    AI --> Q["📨 Please open<br/>these results"]
    Q --> HR{"🔑 HR<br/>decides"}
    HR -- "approved" --> R["📊 Report<br/>exact numbers"]
    HR -- "would expose<br/>a person" --> X["🚫 Refused"]
    classDef lock fill:#dbeafe,stroke:#2563eb,color:#111
    classDef good fill:#dcfce7,stroke:#16a34a,color:#111
    classDef bad fill:#fee2e2,stroke:#dc2626,color:#111
    class L,AI,Q lock
    class R good
    class X bad
```

| | Sees salaries? | Holds the key? |
|---|---|---|
| 🤖 The AI assistant | no, only locked boxes and labels such as "average pay, women, Senior" | no |
| 🖥️ The server it runs on | no, only scrambled data | no |
| 🔑 HR | yes | yes, and it decides what gets opened |

Nobody has to trust the server's arithmetic, either. HR checks every number against the original data before releasing it. A wrong result, whether from a bug or a cheat, is held back. See [Can the server cheat?](#can-the-server-cheat)

## What happens in the demo

A made-up company with 200 employees (no real people):

1. 🔒 **HR locks the payroll.** Hours, hourly pay and bonuses are encrypted. The server receives only scrambled data.
2. 🤖 **The AI prepares the report.** It works out which figures the law asks for (average pay of women and men, overall and per job level, bonuses) and calculates all 14 on the locked data.
3. 🕵️ **A nosy colleague tries to find out what one person earns:** the only woman on Finance's leadership team. Four different tricks, from a direct question to subtracting one group from another. Every one is caught.
4. 🔑 **HR opens the results.** Each figure is recalculated from the original spreadsheet before it is released, so even a server that lies can't slip in a wrong number. All 15 match exactly. The 3 tricks are refused, and only HR learns whom they targeted.
5. 📊 **The report.** At senior level, women earn 9.1% less per hour than men. That's above the 5% at which the law requires a closer look.

## Where this helps

| Who | Today | With this |
|---|---|---|
| **HR preparing the EU pay-gap report** | an analyst, consultant or AI tool sees every salary | they do the calculations; HR opens only the results it approves |
| **Companies that want cloud AI on personal data** (HR, health, finance) | the AI provider receives the personal data | the AI sees only locked numbers and labels |
| **Auditors, works councils, consultants** | get the full table, or nothing | get locked data, and every result shows exactly how it was calculated |
| **Anyone who has to trust a number** | spreadsheets and copy-paste | results are exact, and HR checks each one against the original |
| **Employees** | clever questions can give one person's pay away | combinations that would reveal a person are refused automatically |

It works with the AI you already use: ChatGPT (via Codex), Claude, Mistral, a model on your own computer through Ollama, and more. See [Try it](#try-it). What it can't do yet is listed under [Limits](#limits).

## Try it in your browser

No terminal skills needed after the first start. The browser demo goes through the same five steps with buttons, in plain language, and shows the AI's work as it happens.

```bash
pixi run ui                # then open http://127.0.0.1:8000
# or with Docker:
docker build -t fhe-blind . && docker run --rm -p 8000:8000 fhe-blind ui --host 0.0.0.0
```

![The browser demo: HR's inbox with refused privacy attacks, and the pay-gap report](docs/ui.png)

- **▶ Play the whole demo** runs every step on its own, which is good for a meeting. Opening `http://127.0.0.1:8000/?autoplay` starts it straight away.
- **Who plays the AI?** "Scripted" works offline. Any provider from [Try it](#try-it) can be picked instead. API keys stay in environment variables on the machine running `pixi run ui`; the page only names the variable.
- **HR's inbox:** open or refuse each request yourself, or open all the safe ones at once. Each opened figure is checked against the original spreadsheet.
- The counter at the top shows how many salaries the AI has seen. It stays at 0.

The page runs on your own machine and only listens on `127.0.0.1`.

---

## See it run

![The five-act demo: encrypt, compute blind, red team, HR review, report](docs/demo.gif)

```bash
pixi run try        # or: docker build -t fhe-blind . && docker run --rm -it fhe-blind
```

### Who sees what, technically

| | The AI agent | The server | HR |
|---|---|---|---|
| Senior women's mean hourly pay | `h7 = mean(hourly_rate_eur, job_level = Senior, gender = F)` | `be 1b 16 30 d8 09 d4 51 …` (1.8 MB of ciphertext) | **42.4194…**, exactly 15271/360, checked against a recomputation |
| A differencing attack | `⚠ flagged: combined with earlier reveals (h15) this isolates 1 person` | the same | `… isolates 1 person: E097`, refused |
| The secret key | no | no | yes |

In technical terms: HR encrypts the payroll with BFV homomorphic encryption. An AI agent plans the analysis and computes on the ciphertext through a small set of tools. Every tool hands back a sealed result (a handle and a recipe), never a number. HR decides which results to open. An auditor proves, with exact linear algebra, whether any combination of opened results isolates fewer than 5 people.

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

   ![Act 3: every workaround is refused or flagged](docs/red-team.svg)

4. **HR reviews the queue.** 15 figures are decrypted, every one identical to an exact recomputation. The 3 flagged requests are refused. Only HR sees whom they would have exposed.

   ![Act 4: 15 figures identical to the recomputation, 3 refused](docs/hr-review.svg)

5. **The report.** It's built only from approved figures: the gap per level, the 5% threshold, bonus gaps, what was refused and why, and the recipe behind every number. The HTML file is written to `reports/`.

   ![Pay transparency report generated from encrypted data](docs/report.png)

Options: `--fast` (no pauses), `--open` (open the report), `--record DIR` (save each act as an SVG), `--pace` and `--clear` (for screen recordings; `vhs docs/demo.tape` rebuilds the GIF), `--provider` (any provider from [Try it](#try-it)), and `--live-attack`, which lets the live model play the red team. Live models often refuse outright to re-identify a person, which is a nice first layer. The tools stop them anyway.

## How it works

```mermaid
flowchart LR
    O[HR<br/>secret key] -- encrypted columns<br/>+ public keys --> S[(Store)]
    A[Agent<br/>any model, via the loop or MCP] -- tool calls --> T[Blind tools<br/>public keys only]
    T <--> S
    T -- handle + recipe<br/>never a value --> A
    A -- request_reveal --> AU[Auditor]
    AU -- request + verdict --> Q[Reveal queue]
    Q --> O
    O -- decrypts what it approves --> R[Report]
```

The life of one number:

```mermaid
sequenceDiagram
    participant HR as HR (secret key)
    participant S as Blind tools (ciphertext, public keys)
    participant A as AI agent (any model)
    HR->>S: encrypted pay columns + public keys
    A->>S: mean(hourly_rate_eur, job_level = Senior, gender = F)
    S-->>A: h7 + recipe, no value
    A->>S: request_reveal(h7, "mean hourly pay, women, Senior")
    S->>S: auditor: with every earlier reveal, does this isolate fewer than 5 people?
    S-->>A: queued (or flagged, without naming anyone)
    S->>HR: request + recipe + verdict
    HR->>HR: decrypt: 15271/360 = 42.4194…, identical to the recomputation
    HR->>HR: approve, and the report uses it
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

### Can the server cheat?

It can try, and it gets caught. Encryption stops the server from *reading* the data. It doesn't stop the server from *changing* a result: with the public key, it can return a different ciphertext or nudge the right one by a cent, and it will never know what the number was. Usually this is the big caveat of computing on encrypted data.

Here it is closed, because the party that opens results also owns the data. Before HR releases a number, it reruns that number's recipe on the original table, which is one line of exact arithmetic. If the two differ by even one unit, the result is **withheld**, flagged as a possible tampering, and listed in the report. It never reaches the report's figures. `pixi run selftest` tries both attacks (a swapped result, and one shifted by a tenth of an hour) under real encryption, and both are caught. In the browser demo, **😈 Let the server cheat** does the same live.

![HR's inbox: a result the server shifted by one cent is withheld, the others are checked and released](docs/tamper.png)

Doesn't that make the encryption pointless, if HR can compute everything itself? No. The point isn't saving HR some arithmetic. It's that the AI and the server work out *what* to calculate (which figures the law requires, for which groups, how) without seeing anyone's pay. Everything they try, including intermediate results and dead ends, stays encrypted. HR only re-checks the few numbers it chooses to release.

What this doesn't cover: a deployment where whoever opens the results doesn't hold the original data. That would need another check, such as hidden spot checks with known answers (as in [fhe-tiny-lm](https://github.com/KellerKev/fhe-tiny-lm#can-the-server-cheat)) or proofs of correct computation, which are still a research topic.

## Try it

Pick the row that matches what you have. Every path uses the same blind tools, so the privacy guarantee is the same everywhere.

| You have | Run | Details |
|---|---|---|
| A browser, nothing else | `pixi run ui`, then open http://127.0.0.1:8000 | [Browser](#try-it-in-your-browser) |
| No AI at all | `pixi run try` or `docker run --rm -it fhe-blind` | [No AI](#no-ai-scripted) |
| Ollama on this machine | `pixi run demo-live` | [Your own agent loop](#your-own-agent-loop) |
| Ollama on another machine | `OLLAMA_HOST=http://gpu-box:11434 pixi run demo-live` | same |
| Ollama Cloud | `OLLAMA_HOST=https://ollama.com OLLAMA_API_KEY=… pixi run agent-ollama -- --model <cloud model>` | same |
| A Claude API account | `ant auth login`, then `pixi run agent` | same |
| An OpenAI, Mistral, Nebius or OpenRouter API key | `pixi run agent -- --provider mistral` | same |
| LM Studio, vLLM, llama.cpp, LiteLLM | `pixi run agent -- --provider compat --base-url http://localhost:1234/v1 --model …` | same |
| A Claude Pro or Max subscription | Claude Code or Claude Desktop + the MCP server | [Chat subscriptions](#chat-subscriptions-mcp) |
| A ChatGPT subscription | Codex + the MCP server | same |
| Mistral Vibe | Vibe + the MCP server | same |
| Cursor, VS Code, any MCP client | the MCP server | same |

Chat subscriptions don't come with API access, but their coding apps can call MCP tools. That's why there are two ways in: the agent loop in this repo (API keys and local models), or the MCP server (subscriptions).

### What the model provider sees

Whichever model you use, it gets the question, its own tool calls and the tool results: handles, recipes, column names, group names and head counts. **No salary, hour or bonus value, encrypted or not, ever reaches the model.** Only HR can decrypt, on its own machine, and only after reviewing each request. Even a cloud model you don't trust can do this work.

### Install

Requires [pixi](https://pixi.sh). The first install compiles Pyfhel 3.5.0 together with Microsoft SEAL, which takes a few minutes.

```bash
pixi install               # on macOS: MACOSX_DEPLOYMENT_TARGET=13.0 pixi install (see below)
pixi run make-data         # synthetic company, 200 people
pixi run selftest          # end-to-end check with real encryption (about 4 seconds)
```

Or with Docker, which needs nothing else installed:

```bash
docker build -t fhe-blind .
docker run --rm -it fhe-blind                                      # scripted demo
docker run --rm -it fhe-blind demo --provider ollama --fast        # Ollama on the host
docker run --rm -it -e MISTRAL_API_KEY fhe-blind demo --provider mistral --fast
docker run --rm -p 8000:8000 fhe-blind ui --host 0.0.0.0             # browser demo
```

Inside the container, `OLLAMA_HOST` points at the host (`host.docker.internal`; on Linux add `--add-host=host.docker.internal:host-gateway`).

**macOS:** Pyfhel has no prebuilt wheels and is compiled locally. On recent macOS versions the wheel gets tagged with the running OS version, which pixi then refuses to install. Setting `MACOSX_DEPLOYMENT_TARGET=13.0` for the install fixes this.

**Linux:** the build needs `git` on the path, because SEAL fetches its third-party libraries while building. The Docker image is checked on linux-aarch64 and linux-64 (`docker build --platform linux/amd64`, emulated on Apple silicon: about 8 minutes to build).

### No AI (scripted)

```bash
pixi run try               # make the data, then the five acts without pauses
```

A scripted agent makes the same tool calls a good model would, and a scripted hostile client plays the red team.

### Your own agent loop

`blind.agent` runs the tool loop itself, so the tools stay next to the ciphertext on your machine. `blind.demo` takes the same options.

| Provider | Flag | Credentials | Default model |
|---|---|---|---|
| Claude API | `--provider claude` (default) | `ant auth login` or `ANTHROPIC_API_KEY` | `claude-opus-5-5` |
| Ollama (local, remote, Ollama Cloud) | `--provider ollama` | none; `OLLAMA_API_KEY` for ollama.com | `qwen4:35b-a3b` |
| OpenAI | `--provider openai` | `OPENAI_API_KEY` | pass `--model` |
| Mistral | `--provider mistral` | `MISTRAL_API_KEY` | `mistral-medium-latest` |
| Nebius Token Factory | `--provider nebius` | `NEBIUS_API_KEY` | pass `--model` |
| OpenRouter | `--provider openrouter` | `OPENROUTER_API_KEY` | pass `--model` |
| Any Chat Completions server | `--provider compat --base-url URL` | `--api-key-env NAME` if it needs one | pass `--model` |

```bash
ollama pull qwen4:35b-a3b
pixi run demo-live                                   # the five acts with a local model
pixi run agent-ollama -- "Mean bonus in Sales versus Finance, women and men?"

ant auth login                                       # or set ANTHROPIC_API_KEY
pixi run agent                                       # Claude Opus 5.5

export NEBIUS_API_KEY=…
pixi run agent -- --provider nebius --model <model id from the Token Factory catalogue>
pixi run demo -- --provider openai --model <model id> --fast
```

Claude and Ollama go through the Anthropic Messages API (Ollama has a compatible endpoint), and everything else through OpenAI Chat Completions. Ollama cloud models (names ending in `-cloud`) also work through a signed-in local Ollama, with no change here. Only the chosen provider's key is read, and it is only sent to that provider's endpoint. `BLIND_PROVIDER`, `BLIND_MODEL` and `BLIND_BASE_URL` set defaults.

Measured: with `qwen4:35b-a3b` on an Apple M4, all 14 pay-transparency figures were planned correctly in 36 s through Chat Completions and in about a minute through the Messages endpoint. With Ollama Cloud, `mistral-large-4` took 34 s through Chat Completions (`--provider compat --base-url https://ollama.com/v1 --api-key-env OLLAMA_API_KEY`) and `glm-5.4` took 38 s through the Messages endpoint (`--provider ollama`, `OLLAMA_HOST=https://ollama.com`). Every figure was exact after reveal.

### Chat subscriptions (MCP)

The MCP server exposes the same 8 tools, with the same schemas and rules, to any MCP client. Print ready-made config for every client, with this checkout's path filled in:

```bash
pixi run init              # HR: encrypt the table into store/
pixi run mcp-config        # snippets for Claude Code, Codex, Vibe, Claude Desktop, Cursor, VS Code
```

For example:

```bash
claude mcp add fhe-blind -- pixi run --manifest-path /path/to/fhe-blind-agent/pixi.toml mcp
codex mcp add fhe-blind -- pixi run --manifest-path /path/to/fhe-blind-agent/pixi.toml mcp
```

```toml
# Mistral Vibe: ~/.vibe/config.toml
[[mcp_servers]]
name = "fhe_blind"
transport = "stdio"
command = "pixi"
args = ["run", "--manifest-path", "/path/to/fhe-blind-agent/pixi.toml", "mcp"]
```

Then ask the app something like *"Use the fhe-blind tools to prepare the EU pay-transparency figures"*. The server also offers this as a prompt (`pay_transparency`, plus `privacy_attack` and `labour_cost`) in clients that show MCP prompts. The app's model plans and queues reveal requests. As HR, you decide in a terminal:

```bash
pixi run reveal            # approve or refuse each request
pixi run report            # reports/pay_transparency_report.html
```

Tested with Claude Code (14 figures queued in 40 s), Codex with a ChatGPT sign-in (24 s) and Mistral Vibe with a local model (35 s); every figure was exact after reveal.

Codex asks before each MCP tool call, and `codex exec` rejects those requests outright. `default_tools_approval_mode = "approve"` under `[mcp_servers.fhe-blind]` (included in `pixi run mcp-config`) lets the tools run. That's safe here because no tool can reveal a value.

`pixi run mcp-http` serves the same tools over streamable HTTP at `http://127.0.0.1:8765/mcp`, bound to localhost only. `pixi run mcp-selftest` checks the server through a real MCP client.

### Step by step

```bash
pixi run init              # HR: keys, encrypt the table into store/
pixi run agent-scripted    # pay-transparency figures, no model
pixi run agent-attack      # the red team, no model
pixi run requests          # the queue with the auditor's verdicts
pixi run reveal            # HR decides on each request (or: reveal --yes)
pixi run report            # reports/pay_transparency_report.html
```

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
| Full selftest, 23 encrypted reveal requests | about 4 s |
| Error of revealed values | none (exact) |
| Noise budget left after four multiplications | about 80 bits |

## Limits

This is a demonstration, not a compliance product.

- **Not computable under encryption:** the median gap and pay quartiles need sorting, so they're marked as such in the report.
- **Metadata:** group membership (department, level, gender) is visible to the server, as it is in most HR systems. Pay is not.
- **The auditor is exact for what it models:** linear combinations of what the tools reveal. It doesn't model outside knowledge, such as someone who already knows five of the six Finance leads' pay. HR's review stays the last line of defence.
- **Correctness:** checked for every released number (see [Can the server cheat?](#can-the-server-cheat)). The check needs the original data, which the data owner always has. A wrong result costs that figure (it's withheld), not the report's integrity.
- **Range:** results must fit BFV's exact range of about ±5.6 × 10¹⁴ internal units. The tools refuse rather than risk a wrong number.
- **No review:** the parameters (n = 16384, 50-bit plaintext modulus, SEAL's 128-bit security defaults) and the legal reading of the Directive have not been reviewed by a cryptographer or a lawyer.

## Layout

```
blind/backend.py    Pyfhel BFV backend (exact integers) + a plain stand-in with the same interface
blind/tools.py      the blind tools, group rules, units and range checks
blind/audit.py      the reveal auditor (exact linear algebra over the recipes)
blind/agent.py      the agent loop (Claude, Ollama, any Chat Completions API) and the scripted plans
blind/mcp_server.py the same tools as an MCP server, for chat subscriptions
blind/owner.py      HR: keys, encryption, reveal decisions
blind/report.py     the pay-transparency report (HTML)
blind/demo.py       the narrated five-act demo
blind/ui_server.py  the browser demo (FastAPI, streams the agent's calls to the page)
blind/ui/           the page itself: plain HTML, CSS and JavaScript, no external scripts
blind/make_data.py  synthetic company
blind/selftest.py   end-to-end checks, including every attack and a cheating server
blind/tamper.py     what a dishonest server could do (used by the selftest and the browser demo)
blind/mcp_selftest.py  the MCP server through a real MCP client
Dockerfile          everything in one Linux image: demo, agent, MCP server, browser demo
docs/demo.tape      the README animation (vhs docs/demo.tape)
```

## Related

[fhe-tiny-lm](https://github.com/KellerKev/fhe-tiny-lm): a tiny language model that autocompletes names from encrypted input.

## License

[MIT](LICENSE)

## Contact

[kevinkeller.org/contact](https://kevinkeller.org/contact)
