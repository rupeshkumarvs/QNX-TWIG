"""THE feature: explain a deadline miss. One computation, many formats.

explain(path) runs the Evidence Spine manifest, the causal investigator and (for measured preemption) the what-if model once.
render(path, result, fmt) only formats that result; no format adds or hides a finding.
Formats: text (terminal) | json | md (PR comment) | html (standalone dossier) | sarif (code scanning) | junit (CI test report).
Exit semantics for CI: 0 no misses, 1 misses diagnosed, 2 inconclusive (never a pass on missing evidence).
"""
from __future__ import annotations
import json
from xml.sax.saxutils import escape, quoteattr

from . import dossier, investigate, spine, whatif

FORMATS = ("text", "json", "md", "html", "sarif", "junit")


def explain(path: str) -> dict:
    inv = investigate.investigate(path)
    m = spine.manifest(path)
    advice = whatif.whatif(path, 0) if any(x["verdict"] == "DIAGNOSED" for x in inv["misses"]) else None
    code = 2 if inv["verdict"] == "INCONCLUSIVE" else 1 if inv["misses"] else 0
    return {"run_id": m["run_id"], "provenance_class": m["provenance_class"], "ledger_ok": m["ledger"]["ok"], "limitations": m["limitations"],
            "verdict": inv["verdict"], "misses": inv["misses"], "advice": advice, "exit_code": code, "reason": inv.get("reason")}


def _line(x):
    if x["verdict"] != "DIAGNOSED":
        return f"INCONCLUSIVE: {x.get('reason')}"
    c = x["causes"][0]
    return f"{c['kind']} ({round(c['share'] * 100)} % of excess): {c['text']}"


def _text(r):
    out = [f"{r['verdict']}  run {r['run_id']}  [{r['provenance_class']}]  ledger {'verified' if r['ledger_ok'] else 'NOT VERIFIED'}"]
    for i, x in enumerate(r["misses"], 1):
        out.append(f"  miss {i}: {x['app']} at {x['t_s']} s: {_line(x)}")
        for c in x["causes"]:
            out.append(f"     evidence: {' · '.join(c.get('evidence') or [])}")
            if c.get("config_hint"):
                out.append(f"     config:   {c['config_hint']}")
    a = r["advice"]
    if a:
        out.append(f"  what-if [{a['status']}]: {a['verdict']}" + (f" - {a['recommended']['change']} ({a['recommended']['from']} -> {a['recommended']['to']}), model misses {a['recommended']['model_misses']}" if a.get("recommended") else f" - {a.get('reason', '')}"))
    out += [f"  ! {x}" for x in r["limitations"]]
    return "\n".join(out) + "\n"


def _md(r):
    out = [f"### TWIG: deadline miss explanation: **{r['verdict']}**", f"Run `{r['run_id']}` · provenance **{r['provenance_class']}** · ledger {'verified' if r['ledger_ok'] else '**NOT verified**'}", ""]
    for i, x in enumerate(r["misses"], 1):
        out.append(f"**Miss {i}** `{x['app']}` at {x['t_s']} s: {_line(x)}")
        for c in x["causes"]:
            out.append(f"- evidence: `{' · '.join(c.get('evidence') or [])}`" + (f"\n- configuration question: {c['config_hint']}" if c.get("config_hint") else ""))
    a = r["advice"]
    if a:
        out += ["", f"**What-if** (`{a['status']}`): {a['verdict']}" + (f", {a['recommended']['change']} ({a['recommended']['from']} → {a['recommended']['to']}) removes the miss in the model" if a.get("recommended") else f", {a.get('reason', '')}")]
    out += ["", *[f"> {x}" for x in r["limitations"]]]
    return "\n".join(out) + "\n"


def _sarif(r):
    rules = {}
    results = []
    for x in r["misses"]:
        c = x["causes"][0] if x["causes"] else None
        rid = f"TWIG-MISS-{(c['kind'] if c else 'inconclusive').upper()}"
        rules[rid] = {"id": rid, "shortDescription": {"text": f"deadline miss: {c['kind'] if c else 'inconclusive'}"}}
        loc = (x.get("locations") or [{"file": "events.jsonl", "line": 1}])[0]
        file_, line = loc["file"], loc.get("line") or 1
        results.append({"ruleId": rid, "level": "error" if c else "warning", "message": {"text": _line(x) + f" (evidence: {' · '.join((c or {}).get('evidence') or [])})" + (f" Configuration question: {c['config_hint']}" if c and c.get("config_hint") else "")},
                        "locations": [{"physicalLocation": {"artifactLocation": {"uri": file_}, "region": {"startLine": line}}}],
                        "partialFingerprints": {"twigRun": r["run_id"]}, "properties": {"provenance_class": r["provenance_class"], "verdict": x["verdict"]}})
    return {"version": "2.1.0", "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
            "runs": [{"tool": {"driver": {"name": "twig-explain", "rules": list(rules.values())}}, "results": results}]}


def _junit(r):
    cases, fails, errs = [], 0, 0
    for i, x in enumerate(r["misses"], 1):
        name = quoteattr(f"{x['app']} miss {i}")
        if x["verdict"] == "DIAGNOSED":
            fails += 1
            cases.append(f"<testcase classname=\"twig.explain\" name={name}><failure message={quoteattr(_line(x))}>{escape(_line(x))}</failure></testcase>")
        else:
            errs += 1
            cases.append(f"<testcase classname=\"twig.explain\" name={name}><error message={quoteattr(_line(x))}/></testcase>")
    if not r["misses"]:
        if r["verdict"] == "INCONCLUSIVE":
            errs += 1
            cases.append(f"<testcase classname=\"twig.explain\" name=\"run\"><error message={quoteattr(r.get('reason') or 'inconclusive')}/></testcase>")
        else:
            cases.append("<testcase classname=\"twig.explain\" name=\"no deadline misses\"/>")
    return (f"<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<testsuite name=\"twig-explain\" tests=\"{len(cases)}\" failures=\"{fails}\" errors=\"{errs}\">\n" + "\n".join(cases) + "\n</testsuite>\n")


def render(path: str, r: dict, fmt: str) -> str:
    if fmt not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}; known: {', '.join(FORMATS)}")
    if fmt == "html":
        return dossier.build(path, {"verdict": r["verdict"], "misses": r["misses"]}, r["advice"])
    return {"text": _text, "md": _md, "json": lambda x: json.dumps(x, indent=1, default=str) + "\n", "sarif": lambda x: json.dumps(_sarif(x), indent=1) + "\n", "junit": _junit}[fmt](r)
