"""Twig console: HTTP API + live event stream + the adaptive web UI.
Standard library only (http.server); one process, one SQLite store, one
background worker that drives workflows.

Auth: `Authorization: Bearer <token>` (users come from `twig user add`). The
bearer token is never accepted in a URL. EventSource cannot send headers, so
the client first POSTs /api/stream-ticket (with the bearer header) and opens
/api/stream?ticket=..., a single-use ticket that expires in 60 s. Every
mutating endpoint re-checks the caller's permission server-side; the UI only
hides what the server would refuse anyway."""
from __future__ import annotations

import math
import os
import re
import secrets
import select
import socket
import ssl
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler

from . import cast, websec
from .store import dumps

WEB = os.path.join(os.path.dirname(__file__), "web")
# Pages are served only from this table; everything else under web/ is an asset
# (.js, .css). The console page is static and holds no data: the API is the
# gate (every /api/ route but health and procedures needs a valid token), and
# the page sends a visitor without one to /login.
PAGES = {"/": "landing.html", "/login": "login.html", "/console": "console.html", "/flightdeck": "flightdeck.html"}
MOVED = {"/index.html": "/console"}     # the console used to live at / and /index.html
PII = [(re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[email]"), (re.compile(r"(?<!\d)(?:\+?\d[\d\s-]{8,}\d)(?!\d)"), "[phone]")]


def scrub(text: str) -> str:
    for rx, rep in PII:
        text = rx.sub(rep, text)
    return text


def modules() -> dict:
    """What this build offers, read from the code itself (rule tables, catalogues, evidence on disk). Nothing here is typed in a page."""
    from . import faults, portability, studio
    src = studio.evidence_sources()
    by = {}
    for x in src:
        by[x["kind"]] = by.get(x["kind"], 0) + 1
    console = [
        {"title": "Ask", "blurb": "Type or speak an intent in English, Hindi or Tamil. It becomes a run you can follow step by step."},
        {"title": "Approvals", "blurb": "The plan, the target and the evidence on one card. Approve or reject with a reason."},
        {"title": "Cast", "blurb": "Every person, agent and target the journal recorded, the handoffs between them, and a replay of any run."},
        {"title": "Exchange", "blurb": "Share an experiment as a capsule that carries its own evidence. Edited or relabelled results are refused."},
        {"title": "Knowledge graph", "blurb": "The facts that are currently valid, filed from the ledgers the target signed."},
        {"title": "Metrics", "blurb": "Task completion, policy denials and tool use, counted from the journal."},
    ]
    from . import explain, voice
    return {"console": console, "modules": [
        {"id": "explain", "title": "Explain a deadline miss", "blurb": "The one feature: why was the deadline missed, from trace evidence, with a model-checked fix. Same result as " + ", ".join(explain.FORMATS) + " (twig explain).", "facts": {"formats": list(explain.FORMATS)}},
        {"id": "flightdeck", "title": "Flight Deck", "href": "/flightdeck", "nav": True,
         "blurb": f"3D replay of a QNX system with its causal chain. {len(src)} replay sources: " + ", ".join(f"{n} {k}" for k, n in sorted(by.items())) + ".",
         "facts": {"sources": len(src), "by_provenance": by}},
        {"id": "portability", "title": "Portability Doctor", "blurb": f"{len(portability.RULES)} QNX portability and real-time rules, preprocessor-aware (twig port).",
         "facts": {"rules": len(portability.RULES)}},
        {"id": "voice", "title": "Voice agent", "blurb": f"Speech in, the same assistant, speech out, from open Hugging Face models: {len(voice.WHISPER_LANGS)} languages recognised, Piper voices for ~40 (twig voice).",
         "facts": {"languages": len(voice.WHISPER_LANGS), "stt_models": len(voice.STT) + len(voice.STT_CPP)}},
        {"id": "faults", "title": "Fault laboratory", "blurb": f"{len(faults.CATALOG)} deterministic faults and a model-checked safety supervisor (twig faults).", "facts": {"faults": len(faults.CATALOG)}},
    ]}


# Journal events only an admin sees: server faults (their detail) and sign-in lockouts (client addresses).
ADMIN_EVENTS = {"api_error", "auth_lockout"}
GRAPH_DEPTH_MAX = 6          # /api/graph?depth= is clamped to 0..this


class Api:
    def __init__(self, sys):
        self.sys = sys
        self.presence: dict[str, float] = {}
        self.streams: dict[str, list[threading.Event]] = {}
        self._streams_lock = threading.Lock()

    def stream_open(self, principal: str, cap: int) -> threading.Event:
        """Register a live event stream. Each holds a connection slot, so a principal keeps at most `cap`: the newest
        wins, and the oldest is told to end (a reloaded page must not be refused because of the tab it replaced)."""
        stop = threading.Event()
        with self._streams_lock:
            live = self.streams.setdefault(principal, [])
            live.append(stop)
            while len(live) > cap:
                live.pop(0).set()
        return stop

    def stream_closed(self, principal: str, stop: threading.Event) -> None:
        with self._streams_lock:
            live = self.streams.get(principal, [])
            if stop in live:
                live.remove(stop)
            if not live:
                self.streams.pop(principal, None)

    def visible(self, user, run) -> bool:
        return run["scope"] in user["scopes"]

    def handle(self, method: str, path: str, query: dict, body: dict, user: dict | None):
        S, E = self.sys, self.sys.engine
        if path == "/api/health":
            # public: a count, never the devices' names (those need a token)
            hz = {"ok": True, "schema": S.store.meta("schema_version"), "worker": bool(E._worker),
                  "kill_switch": S.gateway.killed(), "targets": len(S.devices)}
            if user:
                hz["devices"] = list(S.devices)
            return 200, hz
        if path == "/api/modules" and method == "GET":
            return 200, modules()      # public: names and counts of what this build contains, no data
        if path == "/api/procedures" and method == "GET":
            return 200, cast.procedures()      # public: the shape of each procedure, no arguments
        if not user:
            return 401, {"error": "sign in with a token from `twig user add`"}
        self.presence[user["name"]] = time.time()
        can = lambda p: S.identity.can(user, p)  # noqa: E731
        if path.startswith("/api/voice/"):
            return self._voice(method, path[len("/api/voice/"):], query, body, user)
        if path == "/api/deck/port" and method == "POST":
            from . import portability
            text = str(body.get("text", ""))
            if not text.strip() or len(text) > 200_000:
                return 400, {"error": "paste C/C++ source or a build file (up to 200 kB)"}
            name = "pasted.mk" if body.get("kind") == "build" else "pasted.c"
            return 200, {"findings": portability.scan_text(name, text), "rules": len(portability.RULES)}
        if path == "/api/deck/faults" and method == "GET":
            return 200, self._faults()
        if path.startswith("/api/deck/") and method == "GET":
            return self._deck(path[len("/api/deck/"):], query)
        if path in ("/api/geo", "/api/geo/here"):
            return self._geo(method, path, query, body, user, can)
        if path.startswith("/api/exchange/"):
            return self._exchange(method, path[len("/api/exchange/"):], query, body, user, can)
        m = re.fullmatch(r"/api/runs/([\w-]+)(/\w+)?", path)
        if method == "GET":
            if path == "/api/me":
                return 200, {"name": user["name"], "roles": user["roles"], "perms": user["perms"],
                             "capabilities": S.caps.all(user), "scopes": user["scopes"]}
            if path == "/api/runs":
                rows = S.store.q("SELECT id, intent, kind, state, created_by, channel, lang, scope, created, updated "
                                 "FROM runs ORDER BY created DESC LIMIT 100")
                return 200, [r for r in rows if r["scope"] in user["scopes"]]
            if m and not m.group(2):
                r = E.run(m.group(1))
                if not self.visible(user, r):
                    return 403, {"error": "not in your scopes"}
                return 200, {"run": {k: v for k, v in r.items() if k != "slots"}, "view": S.ui.compose(r["id"])}
            if path == "/api/graph":
                try:                         # a walk's cost grows with its depth: keep it small
                    depth = min(max(int(query.get("depth", 2)), 0), GRAPH_DEPTH_MAX)
                except ValueError:
                    return 400, {"error": "depth must be a number"}
                ent = query.get("entity")
                if ent and not ent.count(":"):
                    hit = S.kg.resolve(ent)
                    ent = hit["id"] if hit else None
                return 200, S.kg.graph(ent, depth, user["scopes"])
            if path == "/api/metrics":
                return 200, S.metrics()
            if path == "/api/journal":
                try:
                    after = int(query.get("after", 0))
                except ValueError:
                    return 400, {"error": "after must be a number"}
                ev = S.journal.since(after, query.get("run"), 300)
                return 200, [e for e in ev if self._ev_visible(user, e)]
            if path == "/api/cast":
                # who did what, from the journal; ?run=ID gives that run's handoffs in order (a replay)
                rid = query.get("run")
                if rid:
                    if not re.fullmatch(r"[\w-]{1,64}", rid):
                        return 400, {"error": "bad run id"}
                    try:
                        run = E.run(rid)
                    except KeyError:
                        return 404, {"error": "no such run"}
                    if not self.visible(user, run):
                        return 403, {"error": "not in your scopes"}
                    evs = S.journal.since(0, rid, 2001)
                    return 200, {"run": rid, "story": cast.run_story(evs[:2000]), "truncated": len(evs) > 2000}
                try:
                    n = int(query.get("n", 1500))
                except ValueError:
                    return 400, {"error": "n must be a number"}
                seen: dict = {}
                out = cast.build([e for e in S.journal.recent(n) if self._ev_visible(user, e, seen)])
                # say plainly when the target is a simulation or a test double, never QNX
                from .sim import FakeTwigctl
                out["simulated"] = any(isinstance(getattr(d, "run", None), FakeTwigctl) for d in S.devices.values())
                return 200, out
            if path == "/api/skills":
                return 200, S.registry.cards()
            if path == "/api/presence":
                now = time.time()
                return 200, sorted(n for n, t in self.presence.items() if now - t < 45)
            if path == "/api/approvals":
                return 200, [a for a in S.store.q("SELECT * FROM approvals WHERE state='pending' ORDER BY created")
                             if self.visible(user, E.run(a["run_id"]))]
            m2 = re.fullmatch(r"/api/traces/(\w+)", path)
            if m2:
                # a trace is as visible as the run it belongs to; one that belongs to no run, to admins only
                owner = S.store.one("SELECT scope FROM runs WHERE trace_id=?", (m2.group(1),))
                if owner and owner["scope"] not in user["scopes"]:
                    return 403, {"error": "not in your scopes"}
                if not owner and not (can("admin") and S.telemetry.spans(m2.group(1))):
                    return 404, {"error": "no such trace"}
                return 200, S.telemetry.otlp(m2.group(1))
            if path == "/api/evals":
                return 200, S.store.q("SELECT suite, variant, t, SUM(ok) passed, COUNT(*) n FROM evals "
                                      "GROUP BY suite, variant, t ORDER BY t DESC LIMIT 20")
            return 404, {"error": "no such endpoint"}
        if method == "POST":
            if path == "/api/stream-ticket":
                return 200, {"ticket": S.identity.stream_ticket(user), "ttl_s": 60}
            if path == "/api/intent":
                if not can("intent"):
                    return 403, {"error": "your role cannot start work"}
                text = scrub(str(body.get("text", "")).strip())[:2000]
                if not text:
                    return 400, {"error": "say or type what you want to do"}
                try:
                    r = E.create(text, user, body.get("lang") or None, body.get("channel", "text"),
                                 scope=body.get("scope", "org"))
                except PermissionError as e:
                    return 403, {"error": str(e)}
                except ValueError as e:
                    return 400, {"error": str(e)}
                return 201, {"run": {k: v for k, v in r.items() if k != "slots"}, "view": S.ui.compose(r["id"])}
            m2 = re.fullmatch(r"/api/approvals/(\w+)", path)
            if m2:
                if not can("approve"):
                    return 403, {"error": "your role cannot approve"}
                try:                         # the engine checks the run's scope against the approver's
                    r = E.approve(m2.group(1), user, body.get("decision") == "approve", scrub(str(body.get("reason", ""))))
                except KeyError:
                    return 404, {"error": "no such approval"}
                except PermissionError as e:
                    return 403, {"error": str(e)}
                except RuntimeError as e:
                    return 409, {"error": str(e)}
                return 200, {"run": r["id"], "state": r["state"]}
            if m and m.group(2) == "/cancel":
                if not can("cancel"):
                    return 403, {"error": "your role cannot cancel"}
                try:
                    return 200, {"state": E.cancel(m.group(1), user)["state"]}
                except KeyError:
                    return 404, {"error": "no such run"}
                except PermissionError as e:
                    return 403, {"error": str(e)}
            if m and m.group(2) == "/comments":
                if not can("comment"):
                    return 403, {"error": "your role cannot comment"}
                owner = S.store.one("SELECT scope FROM runs WHERE id=?", (m.group(1),))
                if not owner:
                    return 404, {"error": "no such run"}
                if owner["scope"] not in user["scopes"]:
                    return 403, {"error": "not in your scopes"}
                text = scrub(str(body.get("text", "")).strip())[:4000]
                if not text:
                    return 400, {"error": "empty comment"}
                S.store.x("INSERT INTO comments (run_id, step_id, author, text, t) VALUES (?,?,?,?,?)",
                          (m.group(1), body.get("step"), user["id"], text, time.time()))
                S.journal.append("comment", actor=user["id"], run=m.group(1), subject=body.get("step"), text=text)
                return 201, {"ok": True}
            if path == "/api/capabilities":
                if not can("admin"):
                    return 403, {"error": "admins only"}
                return 200, S.caps.set(body["name"], body.get("scope", "org"), bool(body.get("enabled")),
                                       int(body.get("percent", 100)), user["id"])
            if path == "/api/kill":
                if not can("admin"):
                    return 403, {"error": "admins only"}
                S.store.meta("kill_switch", "1" if body.get("on") else "0")
                S.journal.append("kill_switch", actor=user["id"], on=bool(body.get("on")))
                return 200, {"kill_switch": bool(body.get("on"))}
        return 404, {"error": "no such endpoint"}

    def _geo(self, method, path, query, body, user, can):
        """The Exchange map. Reading it needs only a signed-in user. Saying
        where this installation is needs 'approve': it is shown to everyone
        and offered as the location of capsules shared from here."""
        from .geo import GeoError
        G = self.sys.geo
        if method == "GET" and path == "/api/geo":
            if not can("read"):
                return 403, {"error": "your role cannot read"}
            return 200, G.view(self.sys.exchange.search(user), with_land=query.get("land") == "1")
        if method == "POST" and path == "/api/geo/here":
            if not can("approve"):
                return 403, {"error": "only an approver can say where this installation is"}
            if not isinstance(body, dict):
                return 400, {"error": "send a JSON object"}
            try:
                if body.get("clear") is True:
                    G.clear_here(user["id"])
                    return 200, {"here": None}
                return 200, {"here": G.set_here({k: body.get(k) for k in ("site", "label", "lat", "lon")},
                                                user["id"])}
            except GeoError as e:
                return 422, {"error": str(e)}
        return 405 if path == "/api/geo" else 404, {"error": "no such endpoint"}

    def _voice(self, method, sub, query, body, user):
        """Voice agent. Models are pulled from the CLI (`twig voice pull`), never from the web; audio is never stored."""
        import base64
        from . import voice
        try:
            if method == "GET" and sub == "status":
                return 200, voice.status()
            if method == "GET" and sub == "models":
                inst = voice.installed()
                rows = [{k: m.get(k) for k in ("id", "kind", "engine", "lang", "repo", "note", "quality", "license")} | {"installed": m["id"] in inst}
                        for m in voice.catalog() if (not query.get("kind") or m["kind"] == query["kind"]) and (not query.get("lang") or m.get("lang") in (query["lang"], "multi"))]
                return 200, {"models": rows[:400], "total": len(rows)}
            if method != "POST":
                return 405, {"error": "method not allowed"}
            lang = str(body.get("lang") or "")[:8] or None
            if sub == "speak":
                r = voice.synthesize(scrub(str(body.get("text", ""))), lang or "en")
                return (200 if not r.get("blocked") else 409), r
            if sub == "turn":
                audio = base64.b64decode(body["audio_b64"], validate=True) if body.get("audio_b64") else None
                r = voice.turn(self.sys, user, audio, scrub(str(body.get("text", ""))) if not audio else None, lang, speak=body.get("speak", True) is not False)
                return (200 if not r.get("blocked") else 409), r
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
        return 404, {"error": "no such endpoint"}

    _fault_check = None

    def _faults(self):
        from . import faults
        if Api._fault_check is None:
            Api._fault_check = faults.check_supervisor()      # exhaustive model check; same answer every time, so computed once
        return {"catalog": {k: (v if isinstance(v, (str, int, float)) else str(v)) for k, v in faults.CATALOG.items()}, "supervisor": Api._fault_check}

    def _deck(self, sub, query):
        """Flight Deck (read-only). Sources are chosen by id from a server-built list, never by path."""
        from . import studio
        if sub == "sources":
            return 200, studio.evidence_sources()
        if sub == "replay":
            try:
                return 200, studio.load_source(query.get("source", "model:fusion_overrun"))
            except (KeyError, FileNotFoundError, ValueError) as e:
                return 404, {"error": str(e)}
        if sub in ("manifest", "investigate", "events", "whatif", "dossier", "explain") and query.get("source", "").startswith("ev:"):
            from . import dossier, explain, investigate, spine, whatif
            sid = query["source"]
            if sid not in {x["id"] for x in studio.evidence_sources()}:
                return 404, {"error": "unknown source"}
            path = str(studio.ROOT / sid[3:])
            try:
                return 200, {"manifest": spine.manifest, "investigate": investigate.investigate, "events": lambda p: (lambda e: {**e, "events": e["events"][:2000]})(spine.events(p)),
                              "whatif": lambda p: whatif.whatif(p, int(query.get("miss", 0) or 0)), "dossier": lambda p: {"html": dossier.build(p)},
                              "explain": lambda p: (lambda r, f: {"format": f, "exit_code": r["exit_code"], "body": explain.render(p, r, f)})(explain.explain(p), query.get("format", "text"))}[sub](path)
            except FileNotFoundError as e:
                return 404, {"error": str(e)}
            except ValueError as e:
                return 400, {"error": str(e)}
        return 404, {"error": "no such endpoint"}

    def _exchange(self, method, sub, query, body, user, can):
        """TWIG Exchange. Reads need 'read'; creating, importing, publishing and
        reproducing need 'intent' (the same permission that starts any work).
        Approving a reproduction's start step still needs 'approve', in the
        ordinary approvals queue."""
        from . import capsule as C
        from .exchange import ExchangeError
        from .share import FileProvider, ShareError, providers
        S, X, A = self.sys, self.sys.exchange, self.sys.assistant
        m = re.fullmatch(r"capsules/(tc1-[0-9a-f]{4,24}|latest)(?:/(\w+))?", sub)
        try:
            if method == "GET":
                if sub == "summary":
                    s = X.sections(user)
                    return 200, {"counts": s["counts"], "mine": s["mine"], "received": s["received"],
                                 "shareable": s["shareable"], "providers": providers()}
                if sub == "experiments":
                    return 200, X.experiments()
                if sub == "providers":
                    return 200, providers()
                if sub == "capsules":
                    f = {k: query[k] for k in ("app", "flag", "control", "treatment", "verdict", "source", "origin",
                                                "state", "architecture", "qnx_version", "environment") if query.get(k)}
                    return 200, X.search(user, query.get("q", ""), **f)
                if sub == "compare":
                    return 200, X.compare(query["a"], query["b"], user)
                if sub == "devices":
                    return 200, list(S.devices)
                if m and not m.group(2):
                    return 200, X.detail(X.resolve(m.group(1), user)["id"], user)
                if m and m.group(2) == "export":
                    cid = X.resolve(m.group(1), user)["id"]
                    return 200, {"filename": FileProvider.default_name(cid), "text": X.export(cid, user)}
                if m and m.group(2) == "compat":
                    return 200, X.compatibility(m.group(1), query.get("device") or next(iter(S.devices), "default"),
                                                user)
                return 404, {"error": "no such endpoint"}
            if method != "POST":
                return 405, {"error": "method not allowed"}
            if sub == "assistant":
                return 200, A.handle(scrub(str(body.get("text", "")))[:1000], user, body.get("lang") or None,
                                     body.get("focus") or None)
            if sub == "assistant/confirm":
                return 200, A.confirm(user, body.get("id") or None, body.get("lang") or "en")
            if sub == "assistant/cancel":
                return 200, A.cancel(user, body.get("id") or None, body.get("lang") or "en")
            if m and m.group(2) == "inspect":
                return 200, X.mark_inspected(m.group(1), user)
            if not can("intent"):
                return 403, {"error": "your role cannot create, import, publish or reproduce capsules"}
            if sub == "preview":
                return 200, X.preview(dataset=body.get("dataset"), exp=str(body.get("exp", "")),
                                      **_share_opts(body, S.geo))["preview"]
            if sub == "capsules":
                return 201, X.create(user=user, dataset=body.get("dataset"), exp=str(body.get("exp", "")),
                                     **_share_opts(body, S.geo))
            if sub == "import":
                if body.get("url"):
                    return 201, X.import_url(str(body["url"])[:500], user=user)
                text = body.get("text")
                if not isinstance(text, str) or not text.strip():
                    return 400, {"error": "send the capsule's JSON text, or a gist link"}
                return 201, X.import_text(text, user=user, source={"kind": "upload",
                                                                   "name": str(body.get("name") or "")[:120]})
            if m and m.group(2) == "publish":
                if body.get("confirm") is not True:
                    return 400, {"error": "publishing needs confirm: true and a visibility you chose"}
                return 200, X.publish(X.resolve(m.group(1), user)["id"], body.get("visibility"), user=user,
                                      confirmed=True)
            if m and m.group(2) == "reproduce":
                return 201, X.reproduce(m.group(1), user, body.get("device") or next(iter(S.devices), "default"))
            return 404, {"error": "no such endpoint"}
        except ShareError as e:
            return {"not_configured": 503, "bad_url": 400, "refused": 400, "too_large": 413, "not_found": 404,
                    "auth": 502, "rate_limited": 429}.get(e.kind, 502), {"error": str(e), "kind": e.kind,
                                                                          "published": False}
        except (ExchangeError, C.CapsuleError) as e:
            return 422, {"error": "; ".join(e.reasons)[:600], "reasons": e.reasons[:12]}
        except PermissionError as e:
            return 403, {"error": str(e)}
        except KeyError as e:
            return 404, {"error": f"not found: {e.args[0] if e.args else e}"}

    def _ev_visible(self, user, e, cache: dict | None = None) -> bool:
        if e.get("ev") in ADMIN_EVENTS and "admin" not in user.get("perms", ()):
            return False
        if not e.get("run"):
            return True
        rid = e["run"]
        if cache is not None and rid in cache:
            scope = cache[rid]
        else:
            r = self.sys.store.one("SELECT scope FROM runs WHERE id=?", (rid,))
            scope = r["scope"] if r else None
            if cache is not None:
                cache[rid] = scope
        return scope is None or scope in user["scopes"]


def _share_opts(body: dict, geo=None) -> dict:
    """Share options from a request. `location` is opt-in: "here" means this
    installation's site (an approver set it), or the publisher gives
    {label, lat, lon}. Anything else, or nothing, shares no location."""
    if not isinstance(body, dict):
        from .exchange import ExchangeError
        raise ExchangeError("send a JSON object")
    env = body.get("environment")
    loc = body.get("location")
    if loc == "here":
        here = geo.here() if geo else None
        if not here:
            from .exchange import ExchangeError
            raise ExchangeError("this installation has no site yet: an approver sets it on the Exchange map")
        loc = here
    loc = {k: loc.get(k) for k in ("label", "lat", "lon")} if isinstance(loc, dict) else None
    return {"title": (str(body["title"])[:120] if body.get("title") else None),
            "publisher": str(body.get("publisher") or "anonymous")[:40],
            "description": str(body.get("description") or "")[:300],
            "environment": env if env in ("qemu", "board", "vm", "linux-sim") else None,
            "include_raw": body.get("include_raw") is True,
            "include_evidence": body.get("include_evidence") is not False,
            "location": loc}


def make_handler(api: Api, cfg: websec.Config | None = None):
    cfg = cfg or websec.Config.build("127.0.0.1")

    class H(BaseHTTPRequestHandler):
        server_version = "twig"           # no version numbers for a scanner to match
        sys_version = ""

        def version_string(self):
            return self.server_version   # http.server would add " " + sys_version: "twig " with a trailing space
        timeout = cfg.read_timeout_s      # each socket read; the whole request also has cfg.deadline_s

        def log_message(self, fmt, *a):
            if os.environ.get("TWIG_HTTP_LOG"):
                super().log_message(fmt, *a)

        def _addr(self) -> str:
            return websec.client_addr(self.client_address[0], self.headers.get("X-Forwarded-For"), cfg.trusted_proxies)

        def _user(self):
            """The signed-in user, or None. A credential from an address that is locked out is refused unread."""
            h = self.headers.get("Authorization")
            if h is None:
                return None
            addr = self._addr()
            left = cfg.lockout.remaining(addr)
            if left:
                raise websec.Refused(429, f"too many failed sign-ins from this address; retry in {math.ceil(left)} s", left)
            u = api.sys.identity.user(h[7:]) if h.startswith("Bearer ") and len(h) < 512 else None
            if u is None:
                self._failed(addr)
            return u

        def _failed(self, addr: str) -> None:
            secs = cfg.lockout.fail(addr)
            if secs:
                api.sys.journal.append("auth_lockout", addr=addr, seconds=round(secs))

        def _send(self, code, obj, ctype="application/json", extra=()):
            data = obj if isinstance(obj, bytes) else dumps(obj).encode()
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                for k, v in (*websec.headers(cfg.tls), *extra):
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)
            except OSError:          # the client left (or its deadline passed) while we answered
                self.close_connection = True

        def send_error(self, code, message=None, explain=None):
            """http.server's own refusals (a bad request line, oversized headers, an unknown method) as JSON with the
            same headers as everything else, and never echoing what the client sent."""
            self.close_connection = True
            if code == 501:
                code = 405
            self._send(code, {"error": websec.phrase(code)}, extra=(("Allow", "GET, POST"),) if code == 405 else ())

        def _route(self, method):
            if not websec.host_ok(self.headers.get("Host"), cfg.allowed):
                return self._send(421, {"error": "unexpected Host header; if this name is yours, add it to "
                                                 "TWIG_ALLOWED_HOSTS"})
            u = urllib.parse.urlparse(self.path)
            query = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            if method == "GET" and not u.path.startswith("/api/"):
                if u.path in MOVED:
                    return self._send(301, b"", "text/plain", extra=(("Location", MOVED[u.path]),))
                name = PAGES.get(u.path) or u.path.lstrip("/")
                if u.path not in PAGES and not re.fullmatch(r"[a-z0-9_.-]+\.(js|css)", name):
                    return self._send(404, {"error": "not found"})
                p = os.path.join(WEB, name)
                if not os.path.isfile(p):
                    return self._send(404, {"error": "not found"})
                ctype = {"html": "text/html", "js": "text/javascript", "css": "text/css"}[name.rsplit(".", 1)[1]]
                with open(p, "rb") as f:
                    return self._send(200, f.read(), ctype + "; charset=utf-8")
            if u.path == "/api/stream":
                return self._stream(query)
            body = {}
            try:
                if method == "POST":
                    # Capsule imports may be up to capsule.MAX_BYTES (as JSON text, escaped); voice audio 9 MiB; all else 64 KiB.
                    limit = 3 * 1024 * 1024 if u.path == "/api/exchange/import" else 9 * 1024 * 1024 if u.path == "/api/voice/turn" else 65536
                    n = websec.body_length(self.headers, limit)
                    body = websec.parse_json(self.rfile.read(n) if n else b"")
                user = self._user()
            except websec.Refused as e:
                self.close_connection = True
                return self._send(e.code, {"error": e.msg}, extra=(("Retry-After", str(math.ceil(e.retry))),) if e.retry else ())
            try:
                code, obj = api.handle(method, u.path, query, body, user)
            except KeyError as e:
                code, obj = 404, {"error": f"not found: {e.args[0] if e.args else e}"}
            except Exception as e:  # noqa: BLE001 - report, never crash the server, never tell the client the detail
                incident = secrets.token_hex(6)
                api.sys.journal.append("api_error", path=u.path[:200], incident=incident,
                                       error=f"{type(e).__name__}: {e}"[:500])
                code, obj = 500, {"error": "internal error; it was journaled", "incident": incident}
            self._send(code, obj)

        def _stream(self, query):
            addr = self._addr()
            left = cfg.lockout.remaining(addr)
            if left:
                return self._send(429, {"error": "too many failed sign-ins from this address"},
                                  extra=(("Retry-After", str(math.ceil(left))),))
            user = api.sys.identity.redeem_ticket(query.get("ticket"))
            if not user:
                if query.get("ticket"):
                    self._failed(addr)
                return self._send(401, {"error": "a fresh ticket from POST /api/stream-ticket is required"})
            try:
                after = int(query.get("after") or (api.sys.store.one("SELECT MAX(seq) m FROM journal")["m"] or 0))
            except ValueError:
                return self._send(400, {"error": "after must be a number"})
            stop = api.stream_open(user["id"], cfg.streams_per_user)
            self.server.reaper.done(self.connection)     # a live stream may outlast the request deadline; reads still time out
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                for k, v in websec.headers(cfg.tls):
                    self.send_header(k, v)
                self.end_headers()
                opened, ping = time.time(), time.monotonic()
                while not stop.is_set():
                    api.presence[user["name"]] = time.time()
                    api.sys.journal.wait(after, 1)
                    evs = api.sys.journal.since(after, None, 200)
                    for e in evs:
                        after = e["seq"]
                        if api._ev_visible(user, e):
                            self.wfile.write(f"id: {e['seq']}\ndata: {dumps(e)}\n\n".encode())
                    if not evs and time.monotonic() - ping >= 10:
                        self.wfile.write(b": keep-alive\n\n")
                        ping = time.monotonic()
                    self.wfile.flush()
                    # a closed tab, a disabled user or a rotated token ends the stream within about a second
                    if self._client_gone() or not api.sys.identity.session_valid(user["id"], opened):
                        return
            except OSError:          # the client left, or stopped reading for longer than the socket timeout
                return
            finally:
                api.stream_closed(user["id"], stop)

        def _client_gone(self) -> bool:
            """A plain-socket client that hung up reads as end-of-file without blocking. (Under TLS the next write finds out.)"""
            if isinstance(self.connection, ssl.SSLSocket):
                return False
            try:
                readable, _, _ = select.select([self.connection], [], [], 0)
                return bool(readable) and socket.socket.recv(self.connection, 1, socket.MSG_PEEK) == b""
            except (OSError, ValueError):
                return True

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def _not_allowed(self):
            self.close_connection = True
            self._send(405, {"error": "method not allowed"}, extra=(("Allow", "GET, POST"),))

        do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _not_allowed
    return H


def serve(sys, host: str = "127.0.0.1", port: int = 8765, *, tls: tuple[str, str] | None = None,
          deadline_s: float | None = None, max_conns: int | None = None, allowed_hosts: str | None = None,
          lockout: websec.Lockout | None = None, streams_per_user: int | None = None) -> websec.Server:
    """Start the console in a background thread. The keyword arguments override the TWIG_* environment
    (twig/websec.py); `tls` is (certificate file, private key file)."""
    cfg = websec.Config.build(host, tls=tls, deadline_s=deadline_s, max_conns=max_conns,
                              allowed_hosts_extra=allowed_hosts, lockout=lockout, streams_per_user=streams_per_user)
    sys.engine.start_worker()
    httpd = websec.Server((host, port), make_handler(Api(sys), cfg), cfg)
    threading.Thread(target=httpd.serve_forever, daemon=True, name="twig-http").start()
    return httpd
