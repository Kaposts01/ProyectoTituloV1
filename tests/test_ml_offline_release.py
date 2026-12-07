"""Release inspection and subprocess import checks; no DB or estimator fitting."""

import hashlib
import io
import json
import zipfile

import pytest

from app.ml.offline_release import FILES, archive
from scripts.ml.bootstrap_offline import verify
from scripts.ml.report_results import summary


def release_fixture(tmp_path):
    source, wheels = tmp_path/"source", tmp_path/"wheels"
    wheels.mkdir()
    for name in FILES:
        path = source/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"# synthetic source\n")
    wheel = b"inert test bytes; never installed"
    (wheels/"demo-1.0-py3-none-any.whl").write_bytes(wheel)
    (source/"requirements-ml.lock").write_text("demo==1.0 --hash=sha256:"+hashlib.sha256(wheel).hexdigest()+"\n", encoding="utf-8")
    (source/"requirements-extract.lock").write_text("# no extra packages\n", encoding="utf-8")
    guide = source/"docs/planning/ml-offline/GUIA-SOCIO.md"
    guide.parent.mkdir(parents=True)
    guide.write_text("Synthetic guide", encoding="utf-8")
    return source, wheels


def test_archive_is_reproducible_and_excludes_credentials_skills_crm_and_migrations(tmp_path):
    source, wheels = release_fixture(tmp_path)
    for name in (".env", ".agents/skills/private/SKILL.md", "alembic/versions/private.py", "app/main.py", ".local/private.json"):
        path = source/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("must never be included", encoding="utf-8")
    first, manifest = archive(source, wheels, source_revision="a"*40)
    second, _ = archive(source, wheels, source_revision="a"*40)
    assert first == second
    with zipfile.ZipFile(io.BytesIO(first)) as zipped:
        names = set(zipped.namelist())
        assert not any(p.startswith(("alembic/", ".agents/", ".local/")) or p == ".env" for p in names)
        assert "app/main.py" not in names and "RELEASE.json" in names
        assert set(manifest["files"]) == names-{"RELEASE.json"}
        extracted = tmp_path/"unpacked"
        zipped.extractall(extracted)
    verify(extracted)
    (extracted/"app/ml/training.py").write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="alterado"):
        verify(extracted)


@pytest.mark.parametrize("case", ["missing-wheel", "extra-wheel", "tampered-wheel", "missing-module"])
def test_incomplete_or_altered_release_fails_closed(tmp_path, case):
    source, wheels = release_fixture(tmp_path)
    if case == "missing-wheel":
        (wheels/"demo-1.0-py3-none-any.whl").unlink()
    elif case == "extra-wheel":
        (wheels/"rogue-1.0-py3-none-any.whl").write_bytes(b"inert")
    elif case == "tampered-wheel":
        (wheels/"demo-1.0-py3-none-any.whl").write_bytes(b"altered")
    else:
        (source/"app/ml/training.py").unlink()
    with pytest.raises(ValueError):
        archive(source, wheels, source_revision="a"*40)


def test_shareable_report_never_copies_metrics_or_raw_private_fields():
    report = {"version": "frozen-evaluation-v1", "phase": "selection", "package_id": "a"*64,
              "plan_id": "b"*64, "report_id": "c"*64,
              "candidates": {"logistic": {"private": "do not disclose"}}, "raw_reason": "do not disclose"}
    output = summary(report)
    assert output["candidate_ids"] == ["logistic"] and not output["metrics_shared"]
    assert "do not disclose" not in json.dumps(output)


def test_private_runtime_directories_do_not_become_release_inputs(tmp_path):
    source, wheels = release_fixture(tmp_path)
    data, _ = archive(source, wheels, source_revision="a"*40)
    with zipfile.ZipFile(io.BytesIO(data)) as zipped:
        zipped.extractall(tmp_path/"package")
    (tmp_path/"package/.local").mkdir()
    (tmp_path/"package/.local/private.json").write_bytes(b"never inspect")
    verify(tmp_path/"package")
    (tmp_path/"package/extra.py").write_text("unexpected", encoding="utf-8")
    with pytest.raises(ValueError, match="Inventario"):
        verify(tmp_path/"package")


def test_bootstrap_initializes_only_new_package_when_parent_is_already_tracked(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from scripts.ml import bootstrap_offline

    source, wheels = release_fixture(tmp_path)
    data, _ = archive(source, wheels, source_revision="a"*40)
    package = tmp_path/"package"
    with zipfile.ZipFile(io.BytesIO(data)) as zipped:
        zipped.extractall(package)
    monkeypatch.setattr(bootstrap_offline, "ROOT", package)
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs["cwd"]))
        return SimpleNamespace(returncode=0, stdout=str(tmp_path).encode("utf-8"))

    monkeypatch.setattr(bootstrap_offline.subprocess, "run", run)
    assert bootstrap_offline.main(["--init-git"]) == 0
    assert all(cwd == package for _, cwd in calls)
    assert any(command[:2] == ["git", "init"] for command, _ in calls)
    (package/".git").mkdir()
    with pytest.raises(ValueError, match="ya tiene Git"):
        bootstrap_offline.main(["--init-git"])
