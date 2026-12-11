"""Counterfactual advice from a real trace: build a model from what the investigator MEASURED, check that the model
reproduces the observed miss, and only then evaluate alternatives. Output is always MODEL_ONLY_UNVERIFIED.

Refuses (INCONCLUSIVE) when the investigation is not a preemption diagnosis, when the loop's period is unknown, or
when the model does not reproduce a miss of similar size. A model that cannot explain the observation is not allowed
to advise. Nothing here is a QNX measurement; a proposal still needs approval, a qcc build and a target run.
"""
from __future__ import annotations
import copy, json, pathlib

from . import investigate, schedmodel, spine

TOL = 0.35     # model response may differ from the observed cycle by this fraction and still count as reproducing it


def _client(path, app):
    p = spine._find(pathlib.Path(path), "events.jsonl")
    for l in p.read_text().splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if e.get("ev") == "client" and e.get("app") == app and e.get("period_ns"):
            return e
    return None


def whatif(path: str, miss_index: int = 0) -> dict:
    inv = investigate.investigate(path)
    base = {"status": "MODEL_ONLY_UNVERIFIED", "provenance": "model", "run_id": inv.get("run_id")}
    if inv["verdict"] in ("NO_MISSES",) or miss_index >= len(inv["misses"]):
        return {**base, "verdict": "INCONCLUSIVE", "reason": "no such deadline miss in this run"}
    mi = inv["misses"][miss_index]
    c = (mi.get("causes") or [{}])[0]
    if mi["verdict"] != "DIAGNOSED" or c.get("kind") != "preemption":
        return {**base, "verdict": "INCONCLUSIVE", "reason": f"the model only advises on measured preemption (this miss: {mi.get('primary') or mi.get('reason')})"}
    cl = _client(path, mi["app"])
    if not cl:
        return {**base, "verdict": "INCONCLUSIVE", "reason": "ledger has no period for this application"}
    us = lambda ns: max(100, int(round(ns / 1000 / schedmodel.TICK_US)) * schedmodel.TICK_US)
    period, budget, lp, hp = us(cl["period_ns"]), us(mi["budget_ns"]), cl["prio"], c["thread"]["prio"]
    own = us(mi["dur_ns"] - c["ns"])                       # the loop's own work in the missed cycle
    cfg = {"cpus": 1, "inherit": True, "threads": [
        {"name": mi["app"], "prio": lp, "period_us": period, "deadline_us": budget, "steps": [["cpu", own]]},
        {"name": c["thread"]["name"], "prio": hp, "period_us": period, "deadline_us": period, "steps": [["cpu", us(c["ns"])]]}]}
    run = lambda k: schedmodel.simulate(k, max(100, period // 1000 * 10), keep_trace=False)
    b = run(cfg)
    resp = b["kpi"]["threads"][mi["app"]].get("max_us", 0)
    observed = mi["dur_ns"] / 1000
    model = {"loop": cfg["threads"][0], "interferer": cfg["threads"][1], "derived_from": "investigator measurements + ledger client event"}
    if b["kpi"]["threads"][mi["app"]]["misses"] == 0 or abs(resp - observed) > TOL * observed:
        return {**base, "verdict": "INCONCLUSIVE", "model": model, "observed_cycle_us": round(observed), "model_response_us": resp,
                "reason": "the model does not reproduce the observed miss, so it is not allowed to advise"}
    options = []
    for label, thread, new in ((f"lower {c['thread']['name']} below the loop", c["thread"]["name"], lp - 1),
                               (f"raise {mi['app']} above {c['thread']['name']}", mi["app"], hp + 1)):
        if not 1 <= new <= 255:
            continue
        k = copy.deepcopy(cfg)
        for t in k["threads"]:
            if t["name"] == thread:
                old, t["prio"] = t["prio"], new
        r = run(k)
        options.append({"change": label, "thread": thread, "from": old, "to": new, "model_misses": r["kpi"]["deadline_misses"],
                        "loop_max_response_us": r["kpi"]["threads"][mi["app"]].get("max_us"), "audit": schedmodel.audit(r)["verdict"]})
    ok = [o for o in options if o["model_misses"] == 0]
    return {**base, "verdict": "PROPOSAL" if ok else "NO_FIX_FOUND", "model": model, "observed_cycle_us": round(observed), "model_response_us": resp,
            "baseline_misses": b["kpi"]["deadline_misses"], "options": options, "recommended": ok[0] if ok else None,
            "note": "Model-only. Not target-verified: needs human approval, a qcc build and a QNX run; raising a control loop's priority also changes what it can starve."}
