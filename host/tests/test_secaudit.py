"""`twig secaudit`: an installation's security posture, checked against its files, users, policy, journal and the way
`twig serve` is (to be) run. Exit 0 = no finding, 1 = finding, 2 = something could not be checked."""
import json
import os
import shutil
import stat
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from twig import secaudit  # noqa: E402
from twig.system import System  # noqa: E402

HOST = os.path.join(os.path.dirname(__file__), "..")


def system(tmp_path):
    home = tmp_path / "home"
    return System(str(home / "twig.db"), devices={}, use_llm=False, memory_path=str(home / "m.json"),
                  datasets_root=str(home / "ds"))


def checks(res):
    return {r["check"]: r for r in res}


def test_a_new_store_is_private_to_its_owner(tmp_path):
    S = system(tmp_path)
    for p in (S.store.path, os.path.dirname(S.store.path)):
        assert stat.S_IMODE(os.stat(p).st_mode) & 0o077 == 0, oct(os.stat(p).st_mode)
    S.store.close()


def test_a_fresh_install_has_no_findings_and_says_what_it_checked(tmp_path):
    S = system(tmp_path)
    S.identity.add_user("ana", ["approver"], ttl_days=30)
    S.identity.add_user("root", ["admin"], ttl_days=30)
    S.journal.append("note", text="hello")
    res = secaudit.audit(S, host="127.0.0.1", env={})
    assert secaudit.verdict(res) == 0, [r for r in res if r["status"] in ("FAIL", "BLOCKED")]
    c = checks(res)
    assert c["journal hash chain"]["status"] == "OK"
    assert c["store file private"]["status"] == "OK" and c["network exposure"]["status"] == "OK"
    assert all(set(r) == {"check", "status", "detail", "fix"} for r in res)
    S.store.close()


def test_findings_come_with_the_command_that_fixes_them_and_never_with_a_secret(tmp_path):
    S = system(tmp_path)
    token = S.identity.add_user("ana", ["admin"])                       # no expiry
    os.chmod(S.store.path, 0o644)
    res = secaudit.audit(S, host="0.0.0.0", env={"TWIG_AUTH_FAIL_LIMIT": "0"})
    c = checks(res)
    assert c["store file private"]["status"] == "FAIL" and "chmod 600" in c["store file private"]["fix"]
    assert c["network exposure"]["status"] == "FAIL" and "--tls-cert" in c["network exposure"]["fix"]
    assert c["sign-in lockout"]["status"] == "WARN"
    assert c["token expiry"]["status"] == "WARN" and "ana" in c["token expiry"]["detail"]
    assert c["four-eyes approval"]["status"] == "WARN"
    assert token not in json.dumps(res)
    assert secaudit.verdict(res) == 1
    S.store.close()


def test_an_edited_journal_is_a_finding(tmp_path):
    S = system(tmp_path)
    S.journal.append("note", text="hello")
    S.journal.append("note", text="world")
    S.store.x("UPDATE journal SET prefix=replace(prefix, 'hello', 'HELLO')")
    c = checks(secaudit.audit(S, env={}))
    assert c["journal hash chain"]["status"] == "FAIL" and "line" in c["journal hash chain"]["detail"]
    S.store.close()


def test_a_proxy_on_this_machine_counts_as_tls_only_when_it_is_declared(tmp_path):
    S = system(tmp_path)
    assert checks(secaudit.audit(S, host="127.0.0.1", env={}))["network exposure"]["status"] == "OK"
    proxied = checks(secaudit.audit(S, host="127.0.0.1", env={"TWIG_TRUSTED_PROXIES": "127.0.0.1"}))
    assert proxied["network exposure"]["status"] == "OK" and "proxy" in proxied["network exposure"]["detail"]
    S.store.close()


@pytest.mark.skipif(not shutil.which("openssl"), reason="needs the openssl command to make a test certificate")
def test_tls_needs_a_key_only_its_owner_can_read(tmp_path):
    S = system(tmp_path)
    cert, key = str(tmp_path / "c.pem"), str(tmp_path / "k.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-keyout", key, "-out", cert, "-days", "2", "-subj", "/CN=localhost"],
                   check=True, capture_output=True)
    os.chmod(key, 0o600)
    c = checks(secaudit.audit(S, host="0.0.0.0", tls=(cert, key), env={}))
    assert c["network exposure"]["status"] == "OK" and c["TLS certificate and key"]["status"] == "OK"
    os.chmod(key, 0o644)
    c = checks(secaudit.audit(S, host="0.0.0.0", tls=(cert, key), env={}))
    assert c["TLS certificate and key"]["status"] == "FAIL" and "chmod 600" in c["TLS certificate and key"]["fix"]
    S.store.close()


def test_the_cli_exit_code_is_the_verdict(tmp_path):
    env = {**os.environ, "TWIG_HOME": str(tmp_path / "h"), "TWIG_DB": str(tmp_path / "h" / "twig.db"), "PYTHONPATH": HOST}
    env.pop("TWIG_AUTH_FAIL_LIMIT", None)

    def twig(*a):
        return subprocess.run([sys.executable, "-m", "twig", *a], env=env, capture_output=True, text=True, timeout=60)

    ok = twig("secaudit")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    out = json.loads(ok.stdout)
    assert out["verdict"] == "no findings" and out["checks"]
    exposed = twig("secaudit", "--host", "0.0.0.0")
    assert exposed.returncode == 1 and json.loads(exposed.stdout)["verdict"] == "findings"
