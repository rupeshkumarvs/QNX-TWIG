"""The wheel ships what the code reads at run time: every non-Python file
under host/twig must match a package-data pattern in pyproject.toml, or an
installed `twig` would lose console assets, knowledge notes or eval suites.
(CI's `package` job installs the wheel and runs the CLI from outside the
checkout; this test catches the omission in seconds.)"""
import fnmatch
import pathlib

import pytest

tomllib = pytest.importorskip("tomllib")          # Python 3.11+

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_every_runtime_data_file_is_declared_package_data():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text())
    st = cfg["tool"]["setuptools"]
    assert st["package-dir"] == {"": "host"} and st["packages"] == ["twig"] and st["py-modules"] == ["twig_analyze"]
    pats = st["package-data"]["twig"]
    pkg = ROOT / "host" / "twig"
    data = [p.relative_to(pkg).as_posix() for p in pkg.rglob("*")
            if p.is_file() and p.suffix not in (".py", ".pyc") and "__pycache__" not in p.parts]
    assert data, "no data files found: the layout changed"
    missing = [f for f in data if not any(fnmatch.fnmatchcase(f, p) for p in pats)]
    assert not missing, f"not shipped in the wheel: {missing}"
    subpkgs = [p.parent.relative_to(pkg) for p in pkg.rglob("__init__.py") if p.parent != pkg]
    assert not subpkgs, f"sub-packages {subpkgs} are not listed in [tool.setuptools] packages"
    assert cfg["project"]["dependencies"] == [], "the host tools are standard library only"
    assert cfg["project"]["scripts"]["twig"] == "twig.__main__:main"
