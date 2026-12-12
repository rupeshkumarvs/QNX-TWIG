"""Authorization: every object a request names is checked against the caller, server-side, not only in the lists the UI
shows; and a policy file can only make the policy stricter."""
import json
import os
import sys
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from test_system import make  # noqa: E402
from twig.security import DEFAULT_POLICY, load_policy  # noqa: E402
from twig.server import serve  # noqa: E402


def call(base, path, token, body=None):
    r = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                               method="GET" if body is None else "POST",
                               headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.status, json.load(x)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.load(e)
        finally:
            e.close()


@pytest.fixture
def two_scopes():
    """ana (scope org) owns a run waiting for approval; bob is an approver whose only scope is their own."""
    S, _ = make()
    ana = S.identity.add_user("ana", ["approver"])
    bob = S.identity.add_user("bob", ["approver"], scopes=["user:bob"])
    admin = S.identity.add_user("root", ["admin"])
    u = S.identity.user(ana)
    rid = S.engine.create("is kalman better than ema for filter?", u)["id"]
    run = S.engine.drive(rid, timeout=5, sleep=lambda x: None)
    aid = next(a["id"] for a in run["approvals"] if a["state"] == "pending")
    httpd = serve(S, port=0)
    yield f"http://127.0.0.1:{httpd.server_address[1]}", S, rid, aid, run["trace_id"], ana, bob, admin
    httpd.shutdown()
    httpd.server_close()
    S.engine.stop()


def test_another_scope_cannot_act_on_or_read_a_run(two_scopes):
    base, S, rid, aid, trace, ana, bob, _ = two_scopes
    assert call(base, f"/api/runs/{rid}", bob)[0] == 403                            # reading was already refused
    assert call(base, f"/api/runs/{rid}/cancel", bob, {})[0] == 403
    assert call(base, f"/api/runs/{rid}/comments", bob, {"text": "noise"})[0] == 403
    assert call(base, f"/api/approvals/{aid}", bob, {"decision": "approve"})[0] == 403
    assert call(base, f"/api/traces/{trace}", bob)[0] == 403
    run = S.engine.run(rid)
    assert run["state"] != "cancelled" and run["comments"] == []
    assert S.store.one("SELECT state FROM approvals WHERE id=?", (aid,))["state"] == "pending"
    # the owner's scope can do all of it
    assert call(base, f"/api/traces/{trace}", ana)[0] == 200
    assert call(base, f"/api/runs/{rid}/comments", ana, {"text": "looks right"})[0] == 201
    assert call(base, f"/api/approvals/{aid}", ana, {"decision": "approve"})[0] == 200
    assert call(base, f"/api/runs/{rid}/cancel", ana, {})[0] == 200


def test_unknown_runs_and_traces_are_404_not_silently_written(two_scopes):
    base, S, _, _, _, ana, _, admin = two_scopes
    n = S.store.one("SELECT COUNT(*) n FROM journal")["n"]
    assert call(base, "/api/runs/20991231-000000-abcdef/comments", ana, {"text": "x"})[0] == 404
    assert call(base, "/api/runs/20991231-000000-abcdef/cancel", ana, {})[0] == 404
    assert call(base, "/api/traces/" + "0" * 32, ana)[0] == 404
    assert S.store.one("SELECT COUNT(*) n FROM comments")["n"] == 0
    assert S.store.one("SELECT COUNT(*) n FROM journal")["n"] == n                 # nothing journaled for a run that is not there


def test_server_faults_and_lockouts_are_shown_to_admins_only(two_scopes):
    base, S, _, _, _, ana, _, admin = two_scopes
    S.journal.append("api_error", path="/api/x", incident="abc", error="OSError: /srv/twig/secret.db")
    S.journal.append("auth_lockout", addr="203.0.113.7", seconds=30)
    kinds = lambda tok: {e["ev"] for e in call(base, "/api/journal", tok)[1]}  # noqa: E731
    assert not kinds(ana) & {"api_error", "auth_lockout"}
    assert {"api_error", "auth_lockout"} <= kinds(admin)


# --- policy files -----------------------------------------------------------------------------------------------
def test_a_policy_file_can_only_narrow_the_policy(tmp_path):
    f = tmp_path / "policy.json"
    f.write_text(json.dumps({
        "never_agents": [],                                            # try to make target.clear callable...
        "approval_required": [],                                       # ...and drop every human approval
        "agents": {"executor": ["target.clear", "target.start", "policy.edit"], "planner": ["plan.spec"],
                   "ghost": ["target.set"]},
        "humans": {"viewer": ["read", "admin"], "operator": ["read", "intent"]},
        "rate_per_minute": 10 ** 9, "grant_ttl_s": 10 ** 9, "grant_budget": 10 ** 9, "four_eyes": True,
    }))
    p = load_policy(str(f))
    assert set(DEFAULT_POLICY["never_agents"]) <= set(p["never_agents"])
    assert set(DEFAULT_POLICY["approval_required"]) <= set(p["approval_required"])
    assert p["agents"]["executor"] == ["target.start"]                 # narrowed; never_agents tools removed
    assert p["agents"]["planner"] == ["plan.spec"] and "ghost" not in p["agents"]
    assert p["agents"]["research"] == DEFAULT_POLICY["agents"]["research"]   # agents it did not name keep the default
    assert p["humans"]["viewer"] == ["read"] and p["humans"]["operator"] == ["read", "intent"]
    assert p["rate_per_minute"] == DEFAULT_POLICY["rate_per_minute"]
    assert p["grant_ttl_s"] == DEFAULT_POLICY["grant_ttl_s"] and p["grant_budget"] == DEFAULT_POLICY["grant_budget"]
    assert p["four_eyes"] is True                                      # stricter settings are honoured


def test_a_policy_file_may_lower_limits_and_add_restrictions(tmp_path):
    f = tmp_path / "policy.json"
    f.write_text(json.dumps({"rate_per_minute": 30, "grant_ttl_s": 600, "grant_budget": 50,
                             "never_agents": ["target.abort"], "approval_required": ["rollout.revert"],
                             "humans": {"auditor": ["read"], "root": ["read", "admin", "launch_missiles"]}}))
    p = load_policy(str(f))
    assert (p["rate_per_minute"], p["grant_ttl_s"], p["grant_budget"]) == (30, 600, 50)
    assert "target.abort" in p["never_agents"] and "rollout.revert" in p["approval_required"]
    assert p["humans"]["auditor"] == ["read"]                          # a new role, from known permissions only
    assert p["humans"]["root"] == ["read", "admin"]
    assert "target.abort" not in p["agents"]["executor"]               # a new never-agents tool leaves every grant


def test_a_malformed_policy_file_is_refused(tmp_path):
    f = tmp_path / "policy.json"
    f.write_text(json.dumps({"agents": ["not", "a", "map"]}))
    with pytest.raises(ValueError):
        load_policy(str(f))
    f.write_text(json.dumps({"rate_per_minute": "fast"}))
    with pytest.raises(ValueError):
        load_policy(str(f))


# --- token lifecycle --------------------------------------------------------------------------------------------
def test_tokens_rotate_expire_and_disable_without_ever_being_journaled():
    import time
    S, _ = make()
    t1 = S.identity.add_user("ana", ["operator"], ttl_days=1)
    assert S.identity.user(t1)["name"] == "ana"
    t2 = S.identity.rotate("ana")
    assert S.identity.user(t1) is None and S.identity.user(t2)["name"] == "ana"      # the old token is dead at once
    S.store.x("UPDATE principals SET token_expires=? WHERE id='user:ana'", (time.time() - 1,))
    assert S.identity.user(t2) is None                                                # expired
    t3 = S.identity.rotate("ana", ttl_days=30)
    assert S.identity.user(t3)
    ticket = S.identity.stream_ticket(S.identity.user(t3))
    S.identity.set_disabled("ana", True)
    assert S.identity.user(t3) is None and S.identity.redeem_ticket(ticket) is None   # disabling ends tickets too
    S.identity.set_disabled("ana", False)
    assert S.identity.user(t3)
    with pytest.raises(KeyError):
        S.identity.rotate("nobody")
    with pytest.raises(KeyError):
        S.identity.rotate("research")                                                 # agents have no tokens
    with pytest.raises(ValueError):
        S.identity.add_user("bob", ["viewer"], ttl_days=0)
    rows = {u["name"]: u for u in S.identity.users()}
    assert set(rows["ana"]) == {"name", "roles", "scopes", "created", "expires", "disabled"} and not rows["ana"]["disabled"]
    text = "\n".join(S.journal.lines())
    assert not any(t in text for t in (t1, t2, t3)) and "token_hash" not in text
    assert {"token_rotated", "principal_disabled", "principal_enabled"} <= {e["ev"] for e in S.journal.since(0, None, 999)}


def test_a_live_session_ends_when_its_user_is_disabled_or_rotated():
    import time
    S, _ = make()
    S.identity.add_user("ana", ["viewer"])
    opened = time.time()
    assert S.identity.session_valid("user:ana", opened)
    time.sleep(0.01)
    S.identity.rotate("ana")
    assert not S.identity.session_valid("user:ana", opened)                          # opened with the old token
    assert S.identity.session_valid("user:ana", time.time())
    S.identity.set_disabled("ana", True)
    assert not S.identity.session_valid("user:ana", time.time())


def test_cli_manages_users_without_printing_secrets_twice(tmp_path):
    import subprocess
    env = {**os.environ, "TWIG_HOME": str(tmp_path), "TWIG_DB": str(tmp_path / "t.db"), "PYTHONPATH": os.path.join(
        os.path.dirname(__file__), "..")}
    env.pop("TWIG_FLEET", None)
    env.pop("TWIG_TARGET", None)

    def twig(*a):
        p = subprocess.run([sys.executable, "-m", "twig", *a], env=env, capture_output=True, text=True, timeout=60)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)
    added = twig("user", "add", "ana", "--role", "operator", "--ttl-days", "7")
    rotated = twig("user", "rotate", "ana")
    assert added["token"] != rotated["token"] and rotated["token"].startswith("twu_")
    assert twig("user", "disable", "ana")["disabled"] is True
    listed = twig("user", "list")
    assert [u["name"] for u in listed] == ["ana"] and listed[0]["disabled"] is True
    assert "token" not in json.dumps(listed)
