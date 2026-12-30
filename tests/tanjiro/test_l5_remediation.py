import pathlib
import shutil
import sys

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.remediation import (
    RemediationSession,
    RemediationStatus,
    apply_patch_to_workspace,
    candidate_patch,
    create_fixture,
)


def test_create_fixture_is_deliberately_failing(tmp_path):
    fixture = create_fixture(tmp_path)
    assert fixture.exists()
    text = fixture.read_text(encoding="utf-8")
    assert "undefined_symbol" in text


def test_candidate_patch_defines_missing_symbol(tmp_path):
    patch = candidate_patch(tmp_path)
    assert patch.exists()
    text = patch.read_text(encoding="utf-8")
    assert "int undefined_symbol(void)" in text


def test_apply_patch_to_workspace_copy_only(tmp_path):
    fixture = create_fixture(tmp_path)
    patch = candidate_patch(tmp_path)
    # Copy fixture into a temp workspace, apply patch there.
    ws = tmp_path / "workspace"
    ws.mkdir()
    shutil.copy2(fixture, ws / fixture.name)
    ok = apply_patch_to_workspace(ws, patch)
    assert ok is True
    # Original fixture must be untouched.
    assert "undefined_symbol()" in fixture.read_text(encoding="utf-8")
    # Workspace copy must now define the symbol.
    patched = (ws / fixture.name).read_text(encoding="utf-8")
    assert "int undefined_symbol(void)" in patched


def test_remediation_resolves_failure(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    patch = candidate_patch(tmp_path)
    result = session.run(fixture=fixture, patch=patch)
    assert result.status == RemediationStatus.RESOLVED
    assert result.before["status"] != "ok"
    assert result.after["status"] == "ok"
    # Original fixture preserved (still references undefined symbol).
    assert "undefined_symbol()" in fixture.read_text(encoding="utf-8")


def test_remediation_rejects_bad_patch(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    # A patch that does not match the fixture -> rejected.
    bad_patch = tmp_path / "bad.diff"
    bad_patch.write_text(
        "--- a/nonexistent.c\n"
        "+++ b/nonexistent.c\n"
        "@@ -1 +1 @@\n"
        "-foo\n"
        "+bar\n",
        encoding="utf-8",
    )
    result = session.run(fixture=fixture, patch=bad_patch)
    assert result.status == RemediationStatus.REJECTED


def test_remediation_records_before_and_after(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    patch = candidate_patch(tmp_path)
    result = session.run(fixture=fixture, patch=patch)
    assert "before" in result.to_dict()
    assert "after" in result.to_dict()
    assert result.before["status"] == "failed"
    assert result.after["status"] == "ok"
    assert result.remediation_id


def test_remediation_preserves_original_source(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    original = fixture.read_text(encoding="utf-8")
    patch = candidate_patch(tmp_path)
    session.run(fixture=fixture, patch=patch)
    assert fixture.read_text(encoding="utf-8") == original


def test_remediation_checks_regression(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    patch = candidate_patch(tmp_path)
    result = session.run(fixture=fixture, patch=patch)
    assert result.regression is not None
    assert result.regression["file_still_exists"] is True
