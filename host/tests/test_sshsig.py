"""twig.sshsig: verifying `ssh-keygen -Y sign` signatures with the standard
library, and the gate's TG013 rule. The fixtures below were made with
OpenSSH 9.6 ssh-keygen (public key and signatures only; no private key is
in the repository). Tests that sign need ssh-keygen and skip without it."""
import json
import random
import shutil
import subprocess
import sys
import os
import pathlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from twig import gate, sshsig  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
SIM_DEMO = ROOT / "docs" / "evidence" / "sim" / "demo-linux-sim"
QNX_DEMO = ROOT / "docs" / "evidence" / "qnx" / "demo-qnx-x86_64-qemu"
KEYGEN = shutil.which("ssh-keygen")

DATA = b"twig fixture\n"
PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOkmfgLi4DV4w7mfPfHUtmKHLLHYYJr902CKsKoQoyI6"
FP = "SHA256:b0xsQIhiUckeAiD2JtyIm3Huhdb2/HA2v0mdI0/He5A"
SIG = '-----BEGIN SSH SIGNATURE-----\nU1NIU0lHAAAAAQAAADMAAAALc3NoLWVkMjU1MTkAAAAg6SZ+AuLgNXjDuZ898dS2Yocssd\nhgmv3TYIqwqhCjIjoAAAALdHdpZy1sZWRnZXIAAAAAAAAABnNoYTUxMgAAAFMAAAALc3No\nLWVkMjU1MTkAAABAvN+//RSbGXNgL3FQhzuABmzVBh/KxNdieM8xPMvG0CfXPycaOXoMj8\niteQtvmAMnRT0UIiQNZHGAjYX0rSARCw==\n-----END SSH SIGNATURE-----\n'
RSA_SIG = '-----BEGIN SSH SIGNATURE-----\nU1NIU0lHAAAAAQAAARcAAAAHc3NoLXJzYQAAAAMBAAEAAAEBALPkDp6T8VI6NfgpeAJj9t\nqjXS1IBuHzkVY2F2qT2dYJfienZMtJz5+tDXjcXqT7ZCiZ0dPfOJTHO9Vmkm4jn+FUxb6M\nkiQyggsUWfaayhGIaCeg10kWNejdkT8/Z6mE+QQuyDqmOWsF1dFUUDLjCOmXli/RYhCurj\nA0oRwNTNb7lgUfa3kJIJIinE04ZtjD/qM8mKpjai0T5KClY+hD3R6e8n89g7Ejf6KvKuC3\nmzlk1eViDifr5nnTFow2kcQpN7mgPmWdvw4NZiAmR3+ZdyDzssh8VFJ4aDnQuGOBtYusG5\n+e/3cszN8kMFzWP9hLuKp1sVv51OrNxxz0QsQYItkAAAALdHdpZy1sZWRnZXIAAAAAAAAA\nBnNoYTUxMgAAARQAAAAMcnNhLXNoYTItNTEyAAABAAcmjzJ3DnSj4a1AWYzANcj2O9v0gM\nl9WvVvUwJjuqaw+GukYCFQoim/68RWHS3zPMWxsTsrYOXsSDYiqtU07VhE38pGaAp9aL9r\ncfzQhYGVViO+y1j7twu4PCgEIxaBRMMSGdHjEMdZbyJDq2QIK1rvnoRYfF/Chjh9w7Iiv0\nvg6zxKNwefrV/a13nbbRmddlRttzz4G9xNUQMp9PeLVUixb6JtCGAkzSVf9Zoc8NBQ2yvl\nJL7rQpPjNrrPG2iwp/VbsBeRrhw1TB93Rf8zX+7baE9xp1fRyOvqZ7exQ55RvjPWiEZhK6\nyFAdOpaQw4kIsvs0ZJ6IBcbOPI9uKK2iA=\n-----END SSH SIGNATURE-----\n'


def test_rfc8032_ed25519_vectors():
    v = [("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
          "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
         ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
          "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
         ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
          "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a")]
    for pk, msg, sig in v:
        pk, msg, sig = bytes.fromhex(pk), bytes.fromhex(msg), bytes.fromhex(sig)
        assert sshsig.ed25519_verify(pk, msg, sig)
        assert not sshsig.ed25519_verify(pk, msg + b"x", sig)
        bad = bytearray(sig)
        bad[5] ^= 1
        assert not sshsig.ed25519_verify(pk, msg, bytes(bad))
    # s >= L is rejected (signature malleability), and so is a non-canonical point
    pk, msg, sig = bytes.fromhex(v[0][0]), b"", bytes.fromhex(v[0][2])
    s = int.from_bytes(sig[32:], "little") + sshsig._L
    assert not sshsig.ed25519_verify(pk, msg, sig[:32] + s.to_bytes(32, "little"))
    assert not sshsig.ed25519_verify(b"\xff" * 32, msg, sig)


def test_ssh_keygen_signature_verifies_and_every_failure_is_named():
    allowed = f"ops@example.org {PUB}\n"
    r = sshsig.verify(DATA, SIG, allowed, "twig-ledger", "ops@example.org")
    assert r == {"status": "VALID", "fingerprint": FP, "principal": "ops@example.org", "line": 1, "hash": "sha512"}
    assert sshsig.verify(DATA, SIG, allowed, "twig-ledger")["status"] == "VALID"          # any listed principal
    assert sshsig.verify(DATA + b" ", SIG, allowed, "twig-ledger")["status"] == "INVALID"
    assert "namespace" in sshsig.verify(DATA, SIG, allowed, "git")["reason"]
    assert sshsig.verify(DATA, SIG, allowed, "twig-ledger", "eve@example.org")["status"] == "UNTRUSTED"
    assert sshsig.verify(DATA, SIG, "", "twig-ledger")["status"] == "UNTRUSTED"
    # restrictions in allowed_signers are honoured, unknown ones are not trusted loosely
    assert sshsig.verify(DATA, SIG, f'ops@example.org namespaces="git" {PUB}', "twig-ledger")["status"] == "UNTRUSTED"
    assert sshsig.verify(DATA, SIG, f'ops@example.org namespaces="twig-*" {PUB}', "twig-ledger")["status"] == "VALID"
    r = sshsig.verify(DATA, SIG, f'ops@example.org valid-before="20300101" {PUB}', "twig-ledger")
    assert r["status"] == "UNTRUSTED" and "not enforced here" in r["reason"]
    assert sshsig.verify(DATA, SIG, f"*@example.org {PUB}", "twig-ledger", "ops@example.org")["status"] == "VALID"
    assert sshsig.verify(DATA, RSA_SIG, allowed, "twig-ledger")["status"] == "UNSUPPORTED"


def test_mutated_signatures_never_verify_and_never_crash():
    rng = random.Random(2026)
    allowed = f"ops@example.org {PUB}\n"
    body = SIG.splitlines()
    for _ in range(1500):
        lines = list(body)
        i = rng.randrange(1, len(lines) - 1)
        s = list(lines[i])
        s[rng.randrange(len(s))] = rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=!")
        lines[i] = "".join(s)
        r = sshsig.verify(DATA, "\n".join(lines), allowed, "twig-ledger")
        assert r["status"] in ("INVALID", "UNTRUSTED", "UNSUPPORTED", "VALID")
        if r["status"] == "VALID":                # only if the edit decodes to the very same bytes
            assert sshsig.parse_signature("\n".join(lines)) == sshsig.parse_signature(SIG)


def _sign(tmp_path, path, ns="twig-ledger", name="k"):
    key = tmp_path / name
    if not key.exists():
        subprocess.run([KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "t", "-f", str(key)], check=True)
    subprocess.run([KEYGEN, "-q", "-Y", "sign", "-f", str(key), "-n", ns, str(path)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return " ".join((tmp_path / (name + ".pub")).read_text().split()[:2])


@pytest.mark.skipif(not KEYGEN, reason="ssh-keygen not installed")
def test_agrees_with_ssh_keygen_on_fresh_keys(tmp_path):
    rng = random.Random(7)
    for i in range(6):
        f = tmp_path / f"m{i}"
        f.write_bytes(bytes(rng.randrange(256) for _ in range(rng.randrange(0, 4000))))
        pub = _sign(tmp_path, f, name=f"k{i}")
        allowed = tmp_path / "allowed"
        allowed.write_text(f"ci@twig {pub}\n")
        mine = sshsig.verify(f.read_bytes(), (tmp_path / f"m{i}.sig").read_text(), allowed.read_text(), "twig-ledger")
        theirs = subprocess.run([KEYGEN, "-Y", "verify", "-f", str(allowed), "-I", "ci@twig", "-n", "twig-ledger",
                                 "-s", str(tmp_path / f"m{i}.sig")], input=f.read_bytes(), capture_output=True)
        assert mine["status"] == "VALID" and theirs.returncode == 0
        assert sshsig.main(["verify", str(f), "--allowed-signers", str(allowed)]) == 0


def _policy(tmp_path, **sig):
    p = {"signature": sig}
    (tmp_path / "policy.json").write_text(json.dumps(p))
    return gate.load_policy(str(tmp_path / "policy.json"))


def _tg013(g):
    return [(f.level, f.invalid, f.message) for f in g.findings if f.rule == "TG013"]


def test_gate_unsigned_ledger_fails_only_when_a_signature_is_required(tmp_path):
    (tmp_path / "allowed").write_text(f"ops@example.org {PUB}\n")
    ev = tmp_path / "ev"
    shutil.copytree(SIM_DEMO, ev)
    assert _tg013(gate.run(str(ev), gate.load_policy(None))) == []
    g = gate.run(str(ev), _policy(tmp_path, require=True, allowed_signers="allowed"))
    assert g.exit_code == 1 and _tg013(g)[0][:2] == ("error", False) and "not signed" in _tg013(g)[0][2]
    with pytest.raises(gate.PolicyError):
        _policy(tmp_path, require=True)                         # requiring a signature needs a trust root


@pytest.mark.skipif(not KEYGEN, reason="ssh-keygen not installed")
def test_gate_checks_who_signed_and_catches_a_rewritten_chain(tmp_path):
    ev = tmp_path / "ev"
    shutil.copytree(SIM_DEMO, ev)
    pub = _sign(tmp_path, ev / "events.jsonl")
    (tmp_path / "allowed").write_text(f"lab@twig {pub}\n")
    g = gate.run(str(ev), _policy(tmp_path, require=True, allowed_signers="allowed", identity="lab@twig"))
    assert g.exit_code == 0 and _tg013(g)[0][0] == "pass" and "signed by lab@twig" in _tg013(g)[0][2]
    # unknown signer: a policy error, not tampering
    (tmp_path / "other").write_text(f"lab@twig {PUB}\n")
    g = gate.run(str(ev), _policy(tmp_path, require=True, allowed_signers="other"))
    assert g.exit_code == 1 and _tg013(g)[0][:2] == ("error", False)
    # signed but no trust root configured: said, not silently accepted
    g = gate.run(str(ev), gate.load_policy(None))
    assert _tg013(g)[0][0] == "warning"
    # the threat the hash chain cannot see: a whole, internally consistent chain swapped in
    shutil.copy(QNX_DEMO / "events.jsonl", ev / "events.jsonl")
    g = gate.run(str(ev), _policy(tmp_path, require=True, allowed_signers="allowed"))
    assert g.exit_code == 2 and ("error", True) in [x[:2] for x in _tg013(g)]
