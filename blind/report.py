"""The pay-transparency report, built only from figures the owner revealed.

    python -m blind.owner report        # writes reports/pay_transparency_report.html

Reads the reveal queue, recognises figures of the form "mean of <column> over
<group>" from their recipes (not from the agent's free-text labels), and
computes the gaps the EU Pay Transparency Directive (EU) 2023/970 asks for:

  gap = (mean pay of men - mean pay of women) / mean pay of men

Categories with a gap of 5 % or more are flagged: under Article 10 they need a
joint pay assessment unless the gap is justified by objective, gender-neutral
criteria. Every number in the report was decrypted by the owner and matches an
exact recomputation; the report also lists what was refused and why.

Figures that need comparisons (median gap, pay quartiles) cannot be computed
on encrypted data and are marked as such.
"""

from __future__ import annotations

import html
import json
import time
from fractions import Fraction
from pathlib import Path

from . import store as st

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "pay_transparency_report.html"
LEVELS = ["Junior", "Mid", "Senior", "Lead"]
THRESHOLD = Fraction(5, 100)


def _requests() -> list[dict]:
    p = st.STORE / "reveal_requests.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def _mean_of_column(tree: dict):
    """(column, group) if the recipe is a mean of one column over a group, else None."""
    if tree.get("op") != "mean":
        return None
    group = dict(tree.get("group", {}))
    node = tree["args"][0]
    while node["op"] == "filter":
        group.update(node["group"])
        node = node["args"][0]
    if node["op"] != "column":
        return None
    return node["name"], group


def collect() -> dict:
    """Structured figures from the reveal queue."""
    figures: dict[tuple, Fraction] = {}
    provenance, refused, other, withheld = [], [], [], []
    plain = st.load_plain()
    attrs = plain["columns"]
    for r in _requests():
        if r["status"] == "refused":
            refused.append(r)
            continue
        if r["status"] == "mismatch":
            withheld.append(r)
            continue
        if r["status"] != "revealed":
            continue
        meta = json.loads((st.STORE / "handles" / f"{r['handle']}.json").read_text())
        value = Fraction(r["value"])
        parsed = _mean_of_column(meta["tree"])
        provenance.append({**r, "value_f": value})
        if parsed is None:
            other.append({**r, "value_f": value})
            continue
        column, group = parsed
        key = (column, group.get("job_level"), group.get("gender"),
               tuple(sorted((k, v) for k, v in group.items() if k not in ("job_level", "gender"))))
        figures[key] = value

    def fig(column, level, gender):
        return figures.get((column, level, gender, ()))

    def count(level, gender):
        return sum(1 for lv, g in zip(attrs["job_level"], attrs["gender"])
                   if (level is None or lv == level) and g == gender)

    pay_rows = []
    for level in [None] + LEVELS:
        f, m = fig("hourly_rate_eur", level, "F"), fig("hourly_rate_eur", level, "M")
        if f is None or m is None:
            continue
        gap = (m - f) / m
        # The 5 % rule (Article 10) applies to categories of workers, here job levels,
        # not to the company-wide figure.
        pay_rows.append({"category": level or "All employees", "women": f, "men": m,
                         "n_women": count(level, "F"), "n_men": count(level, "M"),
                         "gap": gap, "flag": level is not None and abs(gap) >= THRESHOLD})
    bonus = None
    bf, bm = fig("bonus_eur", None, "F"), fig("bonus_eur", None, "M")
    if bf is not None and bm is not None:
        bonus = {"women": bf, "men": bm, "gap": (bm - bf) / bm if bm else None}
    share = None
    sf, sm = fig("bonus_received", None, "F"), fig("bonus_received", None, "M")
    if sf is not None and sm is not None:
        share = {"women": sf, "men": sm, "diff_pp": (sm - sf) * 100}
    n_x = sum(1 for g in attrs["gender"] if g not in ("F", "M"))
    return {"pay": pay_rows, "bonus": bonus, "share": share, "provenance": provenance,
            "refused": refused, "withheld": withheld, "other": other, "n_other_gender": n_x, "rows": plain["rows"]}


# --------------------------------------------------------------------------- #
#  Formatting
# --------------------------------------------------------------------------- #
def eur(x: Fraction, places: int = 2) -> str:
    return f"€{float(x):,.{places}f}"


def pct(x: Fraction, places: int = 1) -> str:
    """A gap in percent; negative means women are paid more."""
    return f"{float(x) * 100:.{places}f}%"


def exact(x: Fraction) -> str:
    for places in range(0, 7):
        if (x * 10**places).denominator == 1:
            return f"{x:,.{places}f}" if places else f"{int(x):,}"
    return f"{float(x):,.6f}… (= {x.numerator}/{x.denominator})"


def _chart_svg(rows: list[dict]) -> str:
    """Horizontal bars: pay gap per category, zero baseline, dashed 5 % reference."""
    if not rows:
        return ""
    W, label_w, right_pad = 760, 170, 90
    bar_h, band = 22, 44
    top, bottom = 34, 34
    H = top + band * len(rows) + bottom
    plot_w = W - label_w - right_pad
    lo = min(-0.02, min(float(r["gap"]) for r in rows) - 0.01)
    hi = max(0.10, max(float(r["gap"]) for r in rows) + 0.02)

    def x(v: float) -> float:
        return label_w + (v - lo) / (hi - lo) * plot_w

    ticks = [t / 100 for t in range(int(lo * 100) // 2 * 2, int(hi * 100) + 1, 2)]
    parts = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-labelledby="chart-title chart-desc" '
             f'class="chart">']
    parts.append('<desc id="chart-desc">Gender pay gap in mean hourly pay per category, '
                 'with the 5% threshold of the EU Pay Transparency Directive. '
                 'The same values are in the table below.</desc>')
    for t in ticks:
        parts.append(f'<line x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{top - 6}" y2="{H - bottom}" class="grid"/>')
        parts.append(f'<text x="{x(t):.1f}" y="{H - bottom + 18}" class="tick" text-anchor="middle">'
                     f'{t * 100:.0f}%</text>')
    zero = x(0)
    for i, r in enumerate(rows):
        g = float(r["gap"])
        cy = top + band * i + band / 2
        y0 = cy - bar_h / 2
        x0, x1 = (zero, x(g)) if g >= 0 else (x(g), zero)
        w = max(x1 - x0, 0.5)
        rad = min(4, w)
        cls = "bar flag" if r["flag"] else "bar"
        # square at the baseline, 4px rounded data end
        if g >= 0:
            d = (f"M{x0:.1f},{y0:.1f} h{w - rad:.1f} a{rad},{rad} 0 0 1 {rad},{rad} "
                 f"v{bar_h - 2 * rad:.1f} a{rad},{rad} 0 0 1 -{rad},{rad} h-{w - rad:.1f} z")
        else:
            d = (f"M{x1:.1f},{y0:.1f} h-{w - rad:.1f} a{rad},{rad} 0 0 0 -{rad},{rad} "
                 f"v{bar_h - 2 * rad:.1f} a{rad},{rad} 0 0 0 {rad},{rad} h{w - rad:.1f} z")
        tip = (f"{r['category']}: gap {pct(r['gap'], 2)} · women {eur(r['women'])}/h "
               f"(n={r['n_women']}) · men {eur(r['men'])}/h (n={r['n_men']})")
        parts.append(f'<g class="mark" tabindex="0"><title>{html.escape(tip)}</title>'
                     f'<rect x="{label_w}" y="{cy - band / 2:.1f}" width="{plot_w + right_pad}" '
                     f'height="{band}" class="hit"/>'
                     f'<path d="{d}" class="{cls}"/></g>')
        icon = "⚠ " if r["flag"] else ""
        parts.append(f'<text x="{label_w - 12}" y="{cy + 5:.1f}" class="rowlabel" text-anchor="end">'
                     f'{icon}{html.escape(r["category"])}</text>')
        lx = (x1 + 8) if g >= 0 else (x0 - 8)
        anchor = "start" if g >= 0 else "end"
        parts.append(f'<text x="{lx:.1f}" y="{cy + 5:.1f}" class="value" text-anchor="{anchor}">'
                     f'{pct(r["gap"])}</text>')
    parts.append(f'<line x1="{zero:.1f}" x2="{zero:.1f}" y1="{top - 6}" y2="{H - bottom}" class="axis"/>')
    rx = x(float(THRESHOLD))
    parts.append(f'<line x1="{rx:.1f}" x2="{rx:.1f}" y1="{top - 10}" y2="{H - bottom}" class="ref"/>')
    parts.append(f'<text x="{rx + 6:.1f}" y="{top - 14}" class="reflabel">5% threshold</text>')
    parts.append("</svg>")
    return "".join(parts)


CSS = """
.viz-root{color-scheme:light;--page:#f9f9f9;--surface-1:#ffffff;--text-primary:#191919;
--text-secondary:#666666;--grid:#e7e7e7;--axis:#c2c2c2;--border:rgba(11,11,11,.10);
--series-1:#257de0;--serious:#f18a59;--good-text:#006c10;}
@media (prefers-color-scheme: dark){:root:where(:not([data-theme="light"])) .viz-root{
color-scheme:dark;--page:#0b0b0b;--surface-1:#191919;--text-primary:#efefef;--text-secondary:#9c9c9c;
--grid:#303030;--axis:#474747;--border:rgba(255,255,255,.10);--series-1:#338ced;--good-text:#53c556;}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--page:#0b0b0b;--surface-1:#191919;
--text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#303030;--axis:#474747;
--border:rgba(255,255,255,.10);--series-1:#338ced;--good-text:#53c556;}
body{margin:0}
.viz-root{background:var(--page);color:var(--text-primary);
font-family:system-ui,-apple-system,"Segoe UI",sans-serif;line-height:1.5;padding:32px 16px;min-height:100vh}
main{max-width:860px;margin:0 auto}
h1{font-size:26px;margin:0 0 4px;font-weight:650}
h2{font-size:18px;margin:36px 0 10px;font-weight:600}
.sub{color:var(--text-secondary);margin:0 0 24px}
.card{background:var(--surface-1);border:1px solid var(--border);border-radius:12px;padding:20px 24px;margin:16px 0}
.hero{display:flex;gap:40px;flex-wrap:wrap;align-items:flex-end}
.hero .big{font-size:56px;font-weight:650;line-height:1}
.tile .label{color:var(--text-secondary);font-size:14px}
.tile .val{font-size:26px;font-weight:600}
.note{color:var(--text-secondary);font-size:14px}
.chart{width:100%;height:auto;display:block}
.chart .grid{stroke:var(--grid);stroke-width:1}
.chart .axis{stroke:var(--axis);stroke-width:1}
.chart .tick{fill:var(--text-secondary);font-size:12px;font-variant-numeric:tabular-nums}
.chart .rowlabel{fill:var(--text-primary);font-size:14px}
.chart .value{fill:var(--text-primary);font-size:14px;font-weight:600}
.chart .bar{fill:var(--series-1)}
.chart .bar.flag{fill:var(--serious)}
.chart .hit{fill:transparent}
.chart .mark:hover .hit,.chart .mark:focus .hit{fill:var(--grid);opacity:.5}
.chart .mark:focus{outline:none}
.chart .ref{stroke:var(--text-secondary);stroke-width:1.5;stroke-dasharray:6 4}
.chart .reflabel{fill:var(--text-secondary);font-size:12px}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{text-align:right;padding:7px 10px;border-bottom:1px solid var(--grid)}
th:first-child,td:first-child{text-align:left}
th{color:var(--text-secondary);font-weight:500}
td{font-variant-numeric:tabular-nums}
.flagcell{font-weight:600}
code{font-size:12.5px;color:var(--text-secondary);word-break:break-word}
.badge{display:inline-block;border:1px solid var(--border);border-radius:999px;padding:1px 9px;font-size:12.5px}
.ok{color:var(--good-text);font-weight:600}
"""


def build_report(path: Path = OUT) -> Path:
    d = collect()
    path.parent.mkdir(parents=True, exist_ok=True)
    e = html.escape
    pay = d["pay"]
    overall = next((r for r in pay if r["category"] == "All employees"), None)
    levels = [r for r in pay if r["category"] != "All employees"]
    flagged = [r for r in levels if r["flag"]]

    out = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
           f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
           f"<title>Pay transparency report</title><style>{CSS}</style></head>"
           f"<body><div class='viz-root'><main>"]
    out.append("<h1>Pay transparency report</h1>")
    out.append(f"<p class='sub'>Synthetic company, {d['rows']} employees · generated "
               f"{time.strftime('%d %B %Y')} · computed on encrypted payroll data; every figure "
               "was decrypted by the data owner and matches an exact recomputation.</p>")

    if overall:
        out.append("<div class='card hero'>")
        out.append(f"<div><div class='tile label'>Gender pay gap, mean hourly pay</div>"
                   f"<div class='big'>{pct(overall['gap'])}</div></div>")
        out.append(f"<div class='tile'><div class='label'>Women</div><div class='val'>"
                   f"{eur(overall['women'])}/h</div></div>")
        out.append(f"<div class='tile'><div class='label'>Men</div><div class='val'>"
                   f"{eur(overall['men'])}/h</div></div>")
        if d["bonus"] and d["bonus"]["gap"] is not None:
            out.append(f"<div class='tile'><div class='label'>Bonus gap</div><div class='val'>"
                       f"{pct(d['bonus']['gap'])}</div></div>")
        out.append("</div>")

    if pay:
        out.append("<h2 id='chart-title'>Pay gap by job level</h2>")
        out.append("<div class='card'>" + _chart_svg(pay))
        if flagged:
            names = ", ".join(r["category"] for r in flagged)
            out.append(f"<p class='note'>⚠ Above the 5% threshold: <b>{e(names)}</b>. Under "
                       "Article 10 of Directive (EU) 2023/970 this requires a joint pay assessment "
                       "with workers' representatives unless the difference is justified by "
                       "objective, gender-neutral criteria.</p>")
        if overall and levels:
            within = max(abs(float(r["gap"])) for r in levels)
            if abs(float(overall["gap"])) > within:
                out.append("<p class='note'>The company-wide gap is larger than the gap within "
                           "any single level: women are under-represented in the better-paid "
                           "levels. That composition effect is reported, but it is not a "
                           "same-work comparison.</p>")
        out.append("</div>")

        out.append("<h2>Mean gross hourly pay</h2><div class='card'><table>"
                   "<tr><th>Category</th><th>Women</th><th>n</th><th>Men</th><th>n</th>"
                   "<th>Gap</th></tr>")
        for r in pay:
            gap = f"{'⚠ ' if r['flag'] else ''}{pct(r['gap'], 2)}"
            out.append(f"<tr><td>{e(r['category'])}</td><td>{eur(r['women'], 4)}</td>"
                       f"<td>{r['n_women']}</td><td>{eur(r['men'], 4)}</td><td>{r['n_men']}</td>"
                       f"<td class='{'flagcell' if r['flag'] else ''}'>{gap}</td></tr>")
        out.append("</table></div>")

    if d["bonus"] or d["share"]:
        out.append("<h2>Bonus</h2><div class='card'><table>"
                   "<tr><th>Figure</th><th>Women</th><th>Men</th><th>Gap</th></tr>")
        if d["bonus"]:
            b = d["bonus"]
            out.append(f"<tr><td>Mean annual bonus (including none)</td><td>{eur(b['women'])}</td>"
                       f"<td>{eur(b['men'])}</td><td>{pct(b['gap'], 2) if b['gap'] is not None else '–'}</td></tr>")
        if d["share"]:
            s = d["share"]
            out.append(f"<tr><td>Share receiving a bonus</td><td>{float(s['women']) * 100:.1f}%</td>"
                       f"<td>{float(s['men']) * 100:.1f}%</td><td>{float(s['diff_pp']):.1f} pp</td></tr>")
        out.append("</table></div>")

    out.append("<h2>Not in this report</h2><div class='card'><ul>")
    out.append("<li><b>Median pay gap and pay quartiles.</b> Both need sorting or comparisons, "
               "which homomorphic encryption cannot do. Compute them inside the HR system.</li>")
    if d["n_other_gender"]:
        out.append(f"<li><b>Gender X ({d['n_other_gender']} people).</b> Below the minimum group "
                   "size of 5, so no figure is reported; the tools refuse it.</li>")
    out.append("</ul></div>")

    if d["withheld"]:
        out.append("<h2>Results withheld: the server's answer was wrong</h2><div class='card'>"
                   "<p>These results did not match a recomputation from the original data, so they "
                   "were not released. The server may have been tampered with.</p><table>"
                   "<tr><th>Request</th><th style='text-align:left'>Check</th></tr>")
        for r in d["withheld"]:
            out.append(f"<tr><td>{e(r['handle'])}: {e(r['label'])}</td>"
                       f"<td style='text-align:left'>{e(r['mismatch'])}</td></tr>")
        out.append("</table></div>")

    if d["refused"]:
        out.append("<h2>Requests the owner refused</h2><div class='card'><table>"
                   "<tr><th>Request</th><th style='text-align:left'>Reason</th></tr>")
        for r in d["refused"]:
            reason = r.get("risk") or "refused by the owner"
            # Owner-only detail (employee IDs) stays out of the shared report.
            reason = reason.split(":")[0]
            out.append(f"<tr><td>{e(r['handle'])}: {e(r['label'])}</td>"
                       f"<td style='text-align:left'>{e(reason)}</td></tr>")
        out.append("</table></div>")

    out.append("<h2>How each figure was computed</h2><div class='card'><table>"
               "<tr><th>Handle</th><th style='text-align:left'>Recipe (on ciphertext)</th>"
               "<th>Value</th><th>Check</th></tr>")
    for r in d["provenance"]:
        out.append(f"<tr><td>{e(r['handle'])}</td><td style='text-align:left'><code>{e(r['recipe'])}</code></td>"
                   f"<td title='exactly {r['value_f'].numerator}/{r['value_f'].denominator}'>"
                   f"{float(r['value_f']):,.4f}</td><td class='ok'>exact</td></tr>")
    out.append("</table><p class='note'>Every value was computed with BFV homomorphic "
               "encryption by a server that never held the decryption key, then decrypted by the "
               "owner and compared with an exact recomputation on the plaintext table.</p></div>")
    out.append("</main></div></body></html>")
    path.write_text("".join(out))
    return path


def summary_rows() -> list[dict]:
    """For terminal display."""
    return collect()["pay"]
