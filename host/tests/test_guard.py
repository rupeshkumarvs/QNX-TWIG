"""The repository guardrails (scripts/guard.py): clean on the real tree, and each rule demonstrably catches its violation."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import guard  # noqa: E402


def _tree(tmp_path, files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return str(tmp_path), list(files)


def test_real_tree_is_clean_and_repo_map_is_current():
    assert guard.check() == []


def test_cli_exit_codes():
    ok = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "guard.py")], capture_output=True, text=True)
    assert ok.returncode == 0 and "0 violations" in ok.stdout


def test_dom_sink_rule_catches_html_and_eval_but_ignores_comments(tmp_path):
    root, fs = _tree(tmp_path, {"host/twig/web/a.js": "el.innerHTML = x;\n// el.innerHTML = ignored\nconst y = eval('1');\nel.textContent = z;\n"})
    bad = guard.g_dom_sinks(root, fs)
    assert len(bad) == 2 and "a.js:1" in bad[0] and "a.js:3" in bad[1]


def test_same_origin_rule(tmp_path):
    root, fs = _tree(tmp_path, {"host/twig/web/p.html": '<script src="https://cdn.example/x.js"></script><script src="app.js"></script>'})
    assert len(guard.g_same_origin(root, fs)) == 1


def test_stdlib_core_rule_allows_lazy_and_first_party_but_not_module_scope_third_party(tmp_path):
    root, fs = _tree(tmp_path, {"host/twig/ok.py": "import json\nfrom . import x\ndef f():\n    import numpy\n",
                                "host/twig/bad.py": "import json\nimport numpy as np\n", "host/twig_analyze.py": "x = 1\n",
                                "host/twig/first.py": "import twig_analyze\n"})
    bad = guard.g_stdlib_core(root, fs)
    assert len(bad) == 1 and "bad.py:2" in bad[0] and "numpy" in bad[0]


def test_no_weights_and_secrets_rules(tmp_path):
    root, fs = _tree(tmp_path, {"m/voice.onnx": "x", "ok.txt": "fine", "k.txt": "token = hf_" + "a" * 34 + "\n", "target/tool.bin": "x"})
    assert [b.split(":")[0] for b in guard.g_no_weights(root, fs)] == ["m/voice.onnx"]
    assert len(guard.g_secrets(root, fs)) == 1


def test_agents_budget_rule(tmp_path):
    root, fs = _tree(tmp_path, {"AGENTS.md": "x\n" * (guard.AGENTS_MAX_LINES + 5)})
    assert "budget" in guard.g_agents_budget(root, fs)[0]
    assert guard.g_agents_budget(root, []) == ["AGENTS.md is missing"]


def test_agents_md_names_only_commands_that_exist():
    with open(os.path.join(ROOT, "AGENTS.md")) as f:
        text = f.read()
    for script in ("scripts/guard.py", "scripts/repomap.py", "scripts/flightdeck-check.sh", "scripts/ui-exchange-check.sh"):
        assert script in text and os.path.exists(os.path.join(ROOT, script)), script


def test_repo_map_lists_the_target_sources():
    """The map is where a reader starts, so every C source and build file of the target must be on it, nested ones
    included (it once listed target/src/, which does not exist, so no target code was on it at all)."""
    import repomap
    fs = guard.files(ROOT)
    text = repomap.build(ROOT, [f for f in fs if f != "docs/REPO_MAP.md"])
    srcs = [f for f in fs if f.startswith("target/") and f.endswith((".c", ".h", "Makefile"))]
    assert "target/twigd/twigd.c" in srcs and "target/fuzz/fuzz_twigd.c" in srcs
    assert [f for f in srcs if f"`{f[len('target/'):]}`" not in text] == []
