from pathlib import Path

import pytest

from cyrene.platform import version


@pytest.mark.parametrize(("metadata", "label"), [
    ("0.9.0b14", "0.9.0-beta14"),
    ("0.9.0a1", "0.9.0-alpha1"),
    ("0.9.0rc2", "0.9.0-rc2"),
    ("0.9.0b14+fix", "0.9.0-beta14-fix"),
    ("0.9.0-beta14", "0.9.0-beta14"),
    ("0.9.0+fix", "0.9.0-fix"),
    ("0.9.0", "0.9.0"),
    ("0.9.0.1", "0.9.0.1"),
    ("0.9.0.2", "0.9.0.2"),
    ("0.9.1.0", "0.9.1.0"),
    ("0.9.1.1", "0.9.1.1"),
    ("0.9.1.2", "0.9.1.2"),
    ("0.9.1.3", "0.9.1.3"),
    ("0.9.1.4", "0.9.1.4"),
    ("0.9.1.5", "0.9.1.5"),
    ("0.9.1.6", "0.9.1.6"),
    ("0.9.1.7", "0.9.1.7"),
    ("0.9.2.0", "0.9.2.0"),
    ("0.9.2.1", "0.9.2.1"),
    ("0.9.2.2", "0.9.2.2"),
    ("0.9.2.3", "0.9.2.3"),
    ("0.9.2.4", "0.9.2.4"),
    ("0.9.2.5", "0.9.2.5"),
    ("0.9.2.6", "0.9.2.6"),
    ("0.9.2.7", "0.9.2.7"),
    ("0.9.2.8", "0.9.2.8"),
    ("0.9.2.9", "0.9.2.9"),
    ("0.9.2.10", "0.9.2.10"),
    ("0.9.2.11", "0.9.2.11"),
    ("0.9.2.16", "0.9.2.16"),
])
def test_package_metadata_keeps_public_release_label(monkeypatch, metadata, label):
    monkeypatch.setattr(version, "_pyproject_candidates", lambda: [])
    monkeypatch.setattr(version.importlib.metadata, "version", lambda _name: metadata)
    assert version.get_version.__wrapped__() == label


def test_source_checkout_reads_its_project_version_before_installed_metadata(monkeypatch, tmp_path):
    module = tmp_path / "src" / "cyrene" / "platform" / "version.py"
    module.parent.mkdir(parents=True)
    module.touch()
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.9.0-beta14"\n')
    monkeypatch.setattr(version, "__file__", str(module))
    monkeypatch.setattr(version.sys, "frozen", False, raising=False)
    monkeypatch.setattr(version, "_bundle_contents_dir", lambda: None)
    monkeypatch.setattr(version.importlib.metadata, "version", lambda _name: "0.8.0")
    assert version._pyproject_candidates() == [Path(tmp_path) / "pyproject.toml"]
    assert version.get_version.__wrapped__() == "0.9.0-beta14"
