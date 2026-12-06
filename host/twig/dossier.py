"""Incident dossier: one self-contained HTML page (no scripts, no network) from a run's manifest, investigation and what-if."""
from __future__ import annotations
import html, time

from . import investigate, spine, whatif


def build(path: str, inv: dict | None = None, wi: dict | None = None) -> str:
    m, inv = spine.manifest(path), inv or investigate.investigate(path)
    if wi is None and inv["misses"]:
        wi = whatif.whatif(path, 0)
    e = html.escape
    rows = []
    for i, x in enumerate(inv["misses"], 1):
        cs = "".join(f"<li>{e(c['kind'])} ({round(c['share'] * 100)} % of excess): {e(c['text'])}<br><code>{e(' · '.join(c.get('evidence') or []))}</code>"
                     + (f"<br><em>{e(c['config_hint'])}</em>" if c.get("config_hint") else "") + "</li>" for c in x["causes"])
        rows.append(f"<h3>Miss {i}: {e(str(x['app']))} at {e(str(x['t_s']))} s, verdict {e(x['verdict'])}</h3><ul>{cs or '<li>' + e(x.get('reason', '')) + '</li>'}</ul>")
    fx = ""
    if wi:
        fx = f"<h2>What-if (model only)</h2><p>Verdict <b>{e(wi['verdict'])}</b>. {e(wi.get('reason') or wi.get('note') or '')}</p>"
        fx += "<ul>" + "".join(f"<li>{e(o['change'])}: priority {o['from']} → {o['to']}, model misses {o['model_misses']}</li>" for o in wi.get("options", [])) + "</ul>"
    lim = "".join(f"<li>{e(x)}</li>" for x in m["limitations"])
    files = "".join(f"<tr><td>{e(k)}</td><td><code>{e(v['sha256'])}</code></td></tr>" for k, v in m["files"].items())
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Incident dossier {e(m['run_id'])}</title>
<style>body{{font:15px/1.5 system-ui;max-width:860px;margin:2em auto;padding:0 1em;color:#222}}code{{font-size:12px;word-break:break-all}}td{{padding:2px 8px}}.p{{border:1px solid #888;padding:2px 8px;border-radius:99px}}</style></head><body>
<h1>Incident dossier</h1><p><span class="p">{e(m['provenance_class'])}</span> run <code>{e(m['run_id'])}</code> · scenario {e(m['scenario'])} · QNX {e(str(m['target']['qnx_release']))} {e(str(m['target']['arch']))} · execution {e(m['target']['execution'])}</p>
<p>Ledger hash chain: <b>{'verified' if m['ledger']['ok'] else 'NOT verified'}</b> ({m['ledger']['events']} events, head <code>{e(str(m['ledger']['head']))}</code>)</p>
<h2>Why the deadline was missed</h2><p>Investigation verdict: <b>{e(inv['verdict'])}</b> (deterministic; no language model).</p>{''.join(rows)}{fx}
<h2>Limitations</h2><ul>{lim or '<li>none recorded</li>'}</ul><h2>Files</h2><table>{files}</table>
<p><small>Generated {time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())} by TWIG ({e(spine.ANALYSIS_VERSION)}). Re-verify with <code>twig run verify</code>.</small></p></body></html>"""
