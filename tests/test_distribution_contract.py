"""Exercise the distribution verifier with synthetic wheels (no network)."""
from pathlib import Path
import runpy
import zipfile

import pytest

verify = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/verify_distribution.py"))
validate_wheel = verify["validate_wheel"]
REQUIRED = (
    "capwiki/assets/ui/index.html",
    "capwiki/assets/skills/capwiki-router/SKILL.md",
    "capwiki/assets/llm-wiki/skills/llm-wiki/SKILL.md",
    "capwiki/core/workflows.json",
)
BUNDLE = "capwiki/assets/ui/index.html"


def make_wheel(tmp_path, *, omit=None, bundle=b"<html>fixture</html>", entrypoints=True):
    path = tmp_path / "capwiki-0.1.0-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for name in REQUIRED:
            if name != omit:
                archive.writestr(name, bundle if name == BUNDLE else b"fixture")
        archive.writestr("capwiki-0.1.0.dist-info/METADATA", "Name: capwiki\nVersion: 0.1.0\n")
        if entrypoints:
            archive.writestr(
                "capwiki-0.1.0.dist-info/entry_points.txt",
                "[console_scripts]\ncapwiki = capwiki.cli.main:main\ncapwiki-mcp = capwiki.mcp.server:main\n",
            )
    return path


def test_wheel_contains_runtime_assets(tmp_path):
    result = validate_wheel(make_wheel(tmp_path), b"<html>fixture</html>")
    assert result["version"] == "0.1.0"
    assert len(result["sha256"]) == 64


@pytest.mark.parametrize("asset", [name for name in REQUIRED if name != BUNDLE])
def test_distribution_rejects_missing_asset(tmp_path, asset):
    with pytest.raises(ValueError, match="missing"):
        validate_wheel(make_wheel(tmp_path, omit=asset), b"<html>fixture</html>")


def test_distribution_rejects_missing_bundle(tmp_path):
    with pytest.raises(ValueError, match="missing"):
        validate_wheel(make_wheel(tmp_path, omit=BUNDLE), b"<html>fixture</html>")


def test_distribution_rejects_stale_bundle(tmp_path):
    with pytest.raises(ValueError, match="bundle"):
        validate_wheel(make_wheel(tmp_path), b"<html>new build</html>")


def test_distribution_rejects_missing_entrypoints(tmp_path):
    with pytest.raises(ValueError, match="entry"):
        validate_wheel(make_wheel(tmp_path, entrypoints=False), b"<html>fixture</html>")
