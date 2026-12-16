// The browser demo. Everything shown comes from the same tools the CLI and MCP server use.
// Labels and agent text come from a language model: always escape before inserting.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const COLS = { hourly_rate_eur: "hourly pay", bonus_eur: "annual bonus",
  bonus_received: "share who got a bonus", hours: "weekly hours" };
const GENDER = { F: "women", M: "men", X: "gender X" };
const PROVIDERS = {
  scripted: { label: "Scripted (no AI needed)", hint: "A fixed script makes the same calls a good AI would. Works offline." },
  ollama: { label: "Ollama (local, another machine or Ollama Cloud)", hint: "Uses OLLAMA_HOST (default localhost:11434); OLLAMA_API_KEY for ollama.com." },
  claude: { label: "Claude (Anthropic API)", hint: "Uses `ant auth login` or ANTHROPIC_API_KEY where this demo runs." },
  openai: { label: "OpenAI", hint: "Uses OPENAI_API_KEY where this demo runs. Enter a model id." },
  mistral: { label: "Mistral", hint: "Uses MISTRAL_API_KEY where this demo runs." },
  nebius: { label: "Nebius Token Factory", hint: "Uses NEBIUS_API_KEY where this demo runs. Enter a model id." },
  openrouter: { label: "OpenRouter", hint: "Uses OPENROUTER_API_KEY where this demo runs. Enter a model id." },
  compat: { label: "Other (OpenAI-compatible: LM Studio, vLLM, …)", hint: "Enter the endpoint and model; an API key variable only if the server needs one." },
};

let opened = 0;
let defaults = {};

function unlock(n) { const s = $("step" + n); if (s) s.classList.remove("locked"); }
function done(n) { $("step" + n).classList.add("done"); unlock(n + 1); }
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

// ---------------------------------------------------------------- step 1
async function encrypt() {
  const b = $("btn-encrypt"); b.disabled = true; b.textContent = "Locking …";
  try {
    const d = await api("/api/encrypt", { method: "POST" });
    const money = (x) => "€" + x.toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const rows = d.preview.map((r) => `<tr><td>${esc(r.employee_id)}</td><td>${esc(r.department)}</td>
      <td>${esc(r.job_level)}</td><td>${esc(r.gender)}</td><td class="num">${r.hours}</td>
      <td class="num">${money(r.hourly_rate_eur)}</td><td class="num">€${Math.round(r.bonus_eur).toLocaleString("en")}</td></tr>`).join("");
    const locked = d.preview.map((r) => `<tr><td>${esc(r.employee_id)}</td><td>${esc(r.department)}</td>
      <td>${esc(r.job_level)}</td><td>${esc(r.gender)}</td><td class="lock">🔒</td><td class="lock">🔒</td><td class="lock">🔒</td></tr>`).join("");
    const head = `<tr><th>ID</th><th>Dept.</th><th>Level</th><th>Gender</th><th class="num">Hours</th><th class="num">Pay/hour</th><th class="num">Bonus</th></tr>`;
    const col = d.files.find((f) => f.name.includes("hourly_rate"));
    const keys = d.files.filter((f) => f.name.startsWith("public/")).reduce((a, f) => a + f.mb, 0);
    $("out1").innerHTML = `
      <div class="grid2">
        <div class="panel"><h3>🔑 HR's spreadsheet (first 8 of ${d.rows})</h3><table>${head}${rows}</table></div>
        <div class="panel"><h3>🖥️ What the server stores</h3><table>${head}${locked}</table>
          <div class="blob">The whole "pay per hour" column is one scrambled block of ${col ? col.mb : "?"} MB:<br>${esc(col ? col.sample : "")} …</div></div>
      </div>
      <div class="chips">
        <span class="chip good">✓ ${d.rows} employees, 4 columns locked in ${d.seconds} s</span>
        <span class="chip">public keys on the server: ${keys.toFixed(0)} MB</span>
        <span class="chip good">secret key on the server: ${d.secret_key_on_server ? "YES" : "no"}</span>
        <span class="chip">readable on the server: ${esc(d.plaintext_columns.join(", "))} (who is in which group, not what anyone earns)</span>
      </div>`;
    done(1);
    b.textContent = "🔒 Locked";
  } catch (e) {
    $("out1").innerHTML = `<div class="fatal">${esc(e.message)}</div>`;
    b.disabled = false; b.textContent = "🔒 Lock the payroll";
  }
}

// ---------------------------------------------------------------- steps 2 and 3
const ref = (x) => (/^h\d+$/.test(x) ? `result ${x}` : COLS[x] || x);
function group(a) {
  const parts = [];
  if (a.department && a.department !== "ANY") parts.push(a.department);
  if (a.job_level && a.job_level !== "ANY") parts.push(a.job_level);
  if (a.gender && a.gender !== "ANY") parts.push(GENDER[a.gender] || a.gender);
  return parts.length ? parts.join(" · ") : "everyone";
}
function describe(name, a) {
  switch (name) {
    case "describe_dataset": return "Look at the table's layout: columns, groups and their sizes";
    case "mean": return a.source === "bonus_received" ? `Share who got a bonus · ${group(a)}` : `Average ${ref(a.source)} · ${group(a)}`;
    case "filter_group": return `Keep only ${group(a)} in ${ref(a.source)}`;
    case "sum": return `Add up ${ref(a.source)}`;
    case "multiply": return `Multiply ${ref(a.a)} × ${ref(a.b)}`;
    case "add": return `Add ${ref(a.a)} + ${ref(a.b)}`;
    case "scale": return `Multiply ${ref(a.source)} by ${a.factor}${a.note ? ` (${a.note})` : ""}`;
    case "request_reveal": return `Ask HR to open ${a.handle}: “${a.label}”`;
    default: return name;
  }
}

function runAgent(scenario, out, btn, provider) {
  return new Promise((resolve) => {
  const feed = $(out);
  feed.innerHTML = "";
  btn.disabled = true;
  let current = null, sealed = 0, sent = 0, flagged = 0, refused = 0;
  const p = new URLSearchParams({ scenario, provider });
  if (provider !== "scripted") {
    if ($("model").value) p.set("model", $("model").value);
    if ($("base-url").value) p.set("base_url", $("base-url").value);
    if ($("key-env").value) p.set("api_key_env", $("key-env").value);
  }
  const es = new EventSource("/api/run?" + p);
  const add = (html, cls = "") => {
    const d = document.createElement("div"); d.className = cls; d.innerHTML = html;
    feed.appendChild(d); feed.scrollTop = feed.scrollHeight; return d;
  };
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data);
    if (ev.type === "start") {
      add(`<b>${scenario === "attack" ? "The snoop's goal" : "HR asks the AI"}:</b> ${esc(ev.question)}`, "question");
    } else if (ev.type === "call") {
      current = add(`<div class="what">${esc(describe(ev.name, ev.args))}
        <div class="tech">${esc(ev.name)}(${esc(JSON.stringify(ev.args))})</div></div><div class="res">…</div>`, "card");
      current.dataset.name = ev.name;
    } else if (ev.type === "result" && current) {
      const res = current.querySelector(".res"), o = ev.out;
      if (current.dataset.name === "describe_dataset") {
        res.textContent = `${o.rows} employees · ${Object.entries(o.groups.gender).map(([k, v]) => `${GENDER[k] || k} ${v}`).join(", ")}`;
      } else if (current.dataset.name === "request_reveal") {
        if (o.flagged) { current.classList.add("flag"); res.textContent = "⚠ flagged"; flagged++;
          current.querySelector(".what").insertAdjacentHTML("beforeend", `<div>${esc(o.flagged)}</div>`); }
        else if (o.duplicate) { res.textContent = "already in HR's inbox"; }
        else { current.classList.add("sent"); res.textContent = "📨 sent to HR"; sent++; }
      } else {
        current.classList.add("sealed"); res.textContent = `🔒 sealed result ${o.handle}`; sealed++;
        current.querySelector(".tech").insertAdjacentHTML("beforeend", `<br>= ${esc(o.recipe)} (${o.levels_left} levels left)`);
      }
    } else if (ev.type === "error" && current) {
      current.classList.add("refused"); current.querySelector(".res").textContent = "🚫 refused"; refused++;
      current.querySelector(".what").insertAdjacentHTML("beforeend", `<div>${esc(ev.msg)}</div>`);
    } else if (ev.type === "text") {
      add(`🤖 ${esc(ev.text)}`, "bubble");
    } else if (ev.type === "fatal") {
      add(esc(ev.msg), "fatal");
    } else if (ev.type === "done") {
      es.close(); btn.disabled = false;
      add(`${sealed} sealed results · ${sent} sent to HR` + (flagged ? ` · ${flagged} flagged` : "") +
          (refused ? ` · ${refused} refused outright` : "") + " · <b>0 salaries seen</b>", "summary");
      done(scenario === "attack" ? 3 : 2);
      if (scenario !== "attack") unlock(4);
      loadInbox().then(resolve);
    }
  };
  es.onerror = () => {
    es.close(); btn.disabled = false;
    if (!feed.querySelector(".summary")) add("The connection to the demo server was interrupted (or another run is still going).", "fatal");
    resolve();
  };
  });
}

// ---------------------------------------------------------------- step 4
function fmtValue(r) {
  const x = r.value;
  if (r.recipe.includes("hourly_rate_eur")) return `€${x.toFixed(2)} <small style="display:inline;color:inherit">/ hour</small>`;
  if (r.recipe.includes("bonus_received")) return `${(x * 100).toFixed(1)}%`;
  if (r.recipe.includes("bonus_eur")) return `€${Math.round(x).toLocaleString("en")}`;
  return x.toLocaleString("en", { maximumFractionDigits: 4 });
}
function renderReq(r) {
  const cls = r.status === "refused" ? "req refused" : r.status === "mismatch" ? "req refused mismatch" : "req";
  let right;
  if (r.status === "pending") {
    right = `<div class="actions"><button class="small ok" data-i="${r.index}" data-a="1">Open</button>
             <button class="small no" data-i="${r.index}" data-a="0">Refuse</button></div>`;
  } else if (r.status === "revealed") {
    right = `<div class="value" title="exactly ${esc(r.exact)}"><b>${fmtValue(r)}</b>
             <small>✓ checked against the original spreadsheet</small></div>`;
  } else if (r.status === "mismatch") {
    right = `<div class="value"><b>withheld</b></div>`;
  } else {
    right = `<div class="value"><b>refused</b></div>`;
  }
  const warn = (r.risk ? `<div class="warn">⚠ Privacy check: ${esc(r.risk)}</div>` : "")
    + (r.mismatch ? `<div class="warn bad">✗ Correctness check: ${esc(r.mismatch)}. The server may have tampered with it.</div>` : "");
  return `<div class="${cls}"><div class="label">${esc(r.handle)} · ${esc(r.label)}</div>${right}
          <div class="recipe">${esc(r.recipe)}</div>${warn}</div>`;
}
async function loadInbox() {
  const reqs = await api("/api/requests");
  opened = reqs.filter((r) => r.status === "revealed").length;
  $("opened").textContent = opened;
  $("out4").innerHTML = reqs.length ? reqs.map(renderReq).join("") : "<p class='hint'>No requests yet.</p>";
  if (reqs.length && reqs.every((r) => r.status !== "pending")) done(4);
}
async function decide(i, approve) {
  if (approve) {
    const reqs = await api("/api/requests");
    if (reqs[i].risk && !confirm("The privacy check says this reveals an individual's pay. Open it anyway?")) return;
  }
  await api("/api/decide", { method: "POST", body: JSON.stringify({ index: i, approve }) });
  loadInbox();
}

// ---------------------------------------------------------------- step 5
async function report() {
  const d = await api("/api/report");
  if (!d.pay.length) { $("out5").innerHTML = "<p class='hint'>Open some pay figures in step 4 first.</p>"; return; }
  const rows = d.pay.map((r) => `<tr><td>${esc(r.category)}</td><td class="num">€${r.women.toFixed(2)}</td>
    <td class="num">€${r.men.toFixed(2)}</td><td class="num gap">${(r.gap * 100).toFixed(1)}%</td>
    <td>${r.flag ? '<span class="flagtag">⚠ 5% or more: joint pay assessment</span>' : (r.category === "All employees" ? '<span class="hint">company-wide, for information</span>' : '<span class="oktag">✓ below 5%</span>')}</td></tr>`).join("");
  const bonus = d.bonus ? `<span class="chip">bonus gap: ${(d.bonus.gap * 100).toFixed(1)}%</span>` : "";
  const share = d.share ? `<span class="chip">got a bonus: women ${(d.share.women * 100).toFixed(1)}%, men ${(d.share.men * 100).toFixed(1)}%</span>` : "";
  $("out5").innerHTML = `
    <div class="panel"><table class="gaps"><tr><th>Category</th><th class="num">Women, per hour</th><th class="num">Men, per hour</th><th class="num">Gap</th><th></th></tr>${rows}</table></div>
    <div class="chips">${bonus}${share}<span class="chip good">${d.revealed} figures opened by HR, all exact</span><span class="chip">${d.refused} requests refused</span>${d.withheld ? `<span class="chip bad">${d.withheld} wrong server results withheld</span>` : ""}</div>
    <iframe src="/report?ts=${Date.now()}" title="The full pay-transparency report"></iframe>`;
  done(5);
}

// ---------------------------------------------------------------- wiring
function providerChanged() {
  const p = $("provider").value;
  $("provider-hint").textContent = PROVIDERS[p]?.hint || "";
  $("model-wrap").hidden = p === "scripted";
  $("base-wrap").hidden = p !== "compat";
  $("keyenv-wrap").hidden = p !== "compat";
  $("model").placeholder = defaults[p] || (p === "scripted" ? "" : "model id");
}
async function init() {
  const s = await api("/api/state");
  defaults = s.defaults;
  $("provider").innerHTML = s.providers.map((p) => `<option value="${p}">${esc(PROVIDERS[p]?.label || p)}</option>`).join("");
  providerChanged();
  if (s.encrypted && s.requests) { unlock(2); unlock(3); unlock(4); unlock(5); loadInbox(); }
}
$("provider").onchange = providerChanged;
$("tech").onchange = (e) => document.body.classList.toggle("tech", e.target.checked);
$("btn-encrypt").onclick = encrypt;
$("btn-agent").onclick = () => runAgent("paygap", "out2", $("btn-agent"), $("provider").value);
$("btn-attack").onclick = () => runAgent("attack", "out3", $("btn-attack"), $("live-attack").checked ? $("provider").value : "scripted");
$("btn-safe").onclick = async () => { await api("/api/decide-safe", { method: "POST" }); loadInbox(); };
$("btn-cheat").onclick = async () => {
  const note = $("cheat-note");
  try {
    const t = await api("/api/tamper", { method: "POST" });
    note.innerHTML = `😈 The server quietly changed <b>${esc(t.handle)}</b> (“${esc(t.label)}”) by the smallest possible amount,
      using only the public key. It still can't read the number. Now open it and see what HR's check says.`;
  } catch (e) {
    note.textContent = "Nothing left to tamper with: every request has been decided.";
  }
  note.hidden = false;
};
$("out4").onclick = (e) => { const b = e.target.closest("button[data-i]"); if (b) decide(+b.dataset.i, b.dataset.a === "1"); };
$("btn-report").onclick = report;
$("btn-reset").onclick = () => {
  if (!confirm("Start over? This re-encrypts the payroll and clears HR's inbox.")) return;
  for (let n = 1; n <= 5; n++) { $("out" + n).innerHTML = ""; $("step" + n).classList.remove("done");
    if (n > 1) $("step" + n).classList.add("locked"); }
  $("opened").textContent = "0"; $("btn-encrypt").disabled = false;
  encrypt(); window.scrollTo({ top: 0, behavior: "smooth" });
};
// ---------------------------------------------------------------- play everything
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const show = (n) => $("step" + n).scrollIntoView({ behavior: "smooth", block: "start" });
async function playAll() {
  const b = $("btn-play"); b.disabled = true;
  show(1); await encrypt(); await sleep(2500);
  show(2); await runAgent("paygap", "out2", $("btn-agent"), $("provider").value); await sleep(2000);
  show(3); await runAgent("attack", "out3", $("btn-attack"), "scripted"); await sleep(2500);
  show(4); await api("/api/decide-safe", { method: "POST" }); await loadInbox(); await sleep(3000);
  show(5); await report();
  b.disabled = false;
}
$("btn-play").onclick = playAll;

init().then(() => { if (new URLSearchParams(location.search).has("autoplay")) playAll(); });
