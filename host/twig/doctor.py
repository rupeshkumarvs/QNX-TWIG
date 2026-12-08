"""`twig doctor`: exact environment check with the command that fixes each gap. Never reports a missing tool as OK."""
from __future__ import annotations
import os, platform, shutil, socket, sys, tempfile

from . import build, spine


def _npm_root() -> str:
    """Where `npm i -g` installs packages ("" without npm). The pipe is closed and the child reaped."""
    with os.popen("npm root -g 2>/dev/null") as f:
        return f.read().strip()


def checks(port: int = 8765) -> list[dict]:
    out = []
    add = lambda name, status, detail, fix="": out.append({"check": name, "status": status, "detail": detail, "fix": fix})
    v = sys.version_info
    add("python >= 3.10", "OK" if v >= (3, 10) else "FAIL", platform.python_version(), "install Python 3.10+")
    for tool, why, fix in (("node", "browser checks", "install Node 20+"), ("git", "provenance (commit, dirty tree)", "install git"), ("gcc", "linux-sim target build", "apt-get install build-essential")):
        p = shutil.which(tool)
        add(tool, "OK" if p else "MISSING", p or f"needed for {why}", fix)
    sdp = build.detect_sdp()
    add("QNX SDP (qcc, QNX_TARGET)", "OK" if sdp["ready_to_build"] else "BLOCKED", ", ".join(sdp["problems"]) or f"targets {sdp['qcc_targets']}",
        "source ~/qnx800/qnxsdp-env.sh")
    for t in ("mkifs", "tracelogger", "traceprinter", "qemu-system-x86_64", "qemu-system-aarch64"):
        add(t, "OK" if sdp["tools"].get(t) else "MISSING", sdp["tools"].get(t) or "needed for image builds / QEMU runs / kernel traces",
            "install the QNX SDP and QEMU" if t.startswith(("mk", "qemu")) else "part of the QNX SDP")
    try:
        import playwright  # noqa: F401
        pw = True
    except ImportError:
        pw = bool(shutil.which("npx") and os.path.isdir(os.path.join(_npm_root(), "playwright")))
    add("playwright (browser checks)", "OK" if pw else "MISSING", "headless Chromium checks" if pw else "scripts/flightdeck-check.sh cannot run", "npm i -g playwright && npx playwright install chromium")
    home = spine.home().parent
    try:
        os.makedirs(home, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=home):
            pass
        add("TWIG_HOME writable", "OK", str(home))
    except OSError as e:
        add("TWIG_HOME writable", "FAIL", f"{home}: {e}", "set TWIG_HOME to a writable directory")
    with socket.socket() as s:
        free = s.connect_ex(("127.0.0.1", port)) != 0
    add(f"port {port} free", "OK" if free else "BUSY", "twig serve can bind" if free else "another process is listening", f"twig serve --port {port + 1}")
    return out


def summary(res: list[dict]) -> dict:
    bad = [r for r in res if r["status"] in ("FAIL", "BUSY")]
    return {"ok_for_host_work": not bad, "blocked_for_qnx": [r["check"] for r in res if r["status"] in ("BLOCKED", "MISSING") and ("QNX" in r["check"] or r["check"] in ("mkifs", "tracelogger", "traceprinter") or r["check"].startswith("qemu"))]}
