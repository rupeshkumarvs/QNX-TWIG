#!/usr/bin/env python3
"""Executable repository guardrails. One line per violation, exit 1 if any. Stdlib only, ~1 s.

Each rule protects an invariant this project depends on (see AGENTS.md); a rule is added only when a mistake in its class
would be costly and silent. Run: python3 scripts/guard.py   (CI runs it before the test suite.)
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEIGHTS = (".onnx", ".gguf", ".safetensors", ".pt", ".pth", ".ckpt", ".bin", ".h5", ".npz")
BIN_ALLOW = ("target/",)          # compiled-artefact paths that are not model weights
MAX_BYTES = 4 * 1024 * 1024
SECRET = re.compile(r"\b(hf_[A-Za-z0-9]{30,}|ghp_[A-Za-z0-9]{30,}|github_pat_\w{40,}|sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16})\b")
DOM_SINK = re.compile(r"\.(?:innerHTML|outerHTML)\s*[+]?=|insertAdjacentHTML\s*\(|document\.write(?:ln)?\s*\(|(?<![\w.$])eval\s*\(|new\s+Function\s*\(")
AGENTS_MAX_LINES = 90             # the file every agent reads first stays small: that is the token budget


def files(root: str) -> list[str]:
    try:
        out = subprocess.run(["git", "-C", root, "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True, check=True).stdout
        return [f for f in out.split("\n") if f and os.path.isfile(os.path.join(root, f))]
    except (OSError, subprocess.CalledProcessError):
        return [os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) if ".git" not in d for f in fs]


def _read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as f:
        return f.read()


def g_dom_sinks(root, fs):
    """The console builds DOM with textContent only (dom.js): every server value stays text. No HTML sinks, no eval."""
    bad = []
    for f in fs:
        if f.startswith("host/twig/web/") and f.endswith(".js") and not f.endswith(".min.js"):
            for n, line in enumerate(_read(root, f).split("\n"), 1):
                code = re.sub(r"//.*$", "", line)
                if DOM_SINK.search(code):
                    bad.append(f"{f}:{n}: HTML/eval sink ({DOM_SINK.search(code).group(0).strip()}); build DOM with dom.js h()")
    return bad


def g_same_origin(root, fs):
    """CSP is default-src 'self': a page must not load a script, style or frame from another origin."""
    bad = []
    for f in fs:
        if f.startswith("host/twig/web/") and f.endswith(".html"):
            for m in re.finditer(r"<(?:script|link|iframe|img)\b[^>]*\b(?:src|href)=[\"'](https?:)?//", _read(root, f)):
                bad.append(f"{f}: external resource {m.group(0)[:60]!r}; vendor it into host/twig/web instead")
    return bad


def g_stdlib_core(root, fs):
    """Host core imports only the standard library at module scope. Optional engines import lazily inside functions."""
    std = set(sys.stdlib_module_names) | {os.path.basename(f)[:-3] for f in fs if re.fullmatch(r"host/\w+\.py", f)}   # stdlib + first-party host modules
    bad = []
    for f in fs:
        if re.fullmatch(r"host/twig/[\w]+\.py", f):
            for node in ast.parse(_read(root, f)).body:
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else []
                for n in names:
                    top = n.split(".")[0]
                    if top and top not in std and top != "twig":
                        bad.append(f"{f}:{node.lineno}: module-scope import of non-stdlib '{top}'; import it inside the function that needs it")
    return bad


def g_no_weights(root, fs):
    """Model weights and large blobs live in $TWIG_HOME/models (twig voice pull), never in git."""
    bad = []
    for f in fs:
        p = os.path.join(root, f)
        if f.endswith(WEIGHTS) and not f.startswith(BIN_ALLOW):
            bad.append(f"{f}: looks like a model/binary artefact; keep it out of git")
        elif os.path.getsize(p) > MAX_BYTES:
            bad.append(f"{f}: {os.path.getsize(p) >> 20} MB exceeds the {MAX_BYTES >> 20} MB tracked-file limit")
    return bad


def g_secrets(root, fs):
    """No credential-shaped strings in tracked text."""
    bad = []
    for f in fs:
        if os.path.getsize(os.path.join(root, f)) < 600_000 and not f.endswith((".gz", ".kev", ".png", ".webp", ".jpg")):
            for n, line in enumerate(_read(root, f).split("\n"), 1):
                m = SECRET.search(line)
                if m:
                    bad.append(f"{f}:{n}: credential-shaped string ({m.group(0)[:6]}…)")
    return bad


def g_agents_budget(root, fs):
    """AGENTS.md is what every agent reads first. Keep it under the line budget; put detail in docs/ and link to it."""
    if "AGENTS.md" not in fs:
        return ["AGENTS.md is missing"]
    n = len(_read(root, "AGENTS.md").split("\n"))
    return [f"AGENTS.md has {n} lines (budget {AGENTS_MAX_LINES}); move detail into docs/"] if n > AGENTS_MAX_LINES else []


def g_repo_map(root, fs):
    """docs/REPO_MAP.md is generated, so it cannot rot: an agent reads it instead of exploring the tree."""
    sys.path.insert(0, os.path.join(root, "scripts"))
    import repomap
    want = repomap.build(root, fs)
    have = _read(root, "docs/REPO_MAP.md") if "docs/REPO_MAP.md" in fs else ""
    return [] if want == have else ["docs/REPO_MAP.md is stale: run python3 scripts/repomap.py"]


RULES = (g_dom_sinks, g_same_origin, g_stdlib_core, g_no_weights, g_secrets, g_agents_budget, g_repo_map)


def check(root: str = ROOT, rules=RULES) -> list[str]:
    fs = files(root)
    return [m for r in rules for m in r(root, fs)]


if __name__ == "__main__":
    problems = check()
    for p in problems:
        print("GUARD:", p)
    print(f"guard: {len(RULES)} rules, {len(problems)} violation{'s' * (len(problems) != 1)}")
    sys.exit(1 if problems else 0)
