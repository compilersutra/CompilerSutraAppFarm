import difflib
import json
import pathlib
import shutil
import sys

import pytest

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.remediation import (
    RemediationSession,
    RemediationStatus,
    apply_patch_to_workspace,
    candidate_patch,
    create_fixture,
)
from tanjiro.workspaces import workspace

from tanjiro import workspaces


def _compiler() -> str:
    cc = shutil.which("clang") or shutil.which("gcc") or shutil.which("cc")
    assert cc is not None, "a C compiler is required"
    return cc


def _make_patch(
    tmp_path: pathlib.Path,
    original: str,
    patched: str,
    name: str = "remediation-fixture.c",
) -> pathlib.Path:
    diff = difflib.unified_diff(
        original.splitlines(keepends=True),
        patched.splitlines(keepends=True),
        fromfile=f"a/{name}",
        tofile=f"b/{name}",
    )
    patch = tmp_path / f"{name}.diff"
    patch.write_text("".join(diff), encoding="utf-8")
    return patch


def _with_unused_symbol(original: str) -> str:
    """Add the missing symbol plus an unused static.

    The base compile (no -Wall) passes, but the stricter -Wall -Werror
    regression check fails, so this must not be reported as RESOLVED.
    """
    return original.replace(
        "int main(void) {",
        "int undefined_symbol(void) { return 0; }\n"
        "static int unused_candidate;\n"
        "int main(void) {",
    )


@pytest.fixture(autouse=True)
def _cleanup_retained_workspaces(monkeypatch):
    retained: list[str] = []
    original_run = RemediationSession.run

    def run(self, *args, **kwargs):
        result = original_run(self, *args, **kwargs)
        if result.workspace_path:
            retained.append(result.workspace_path)
        return result

    monkeypatch.setattr(RemediationSession, "run", run)
    yield
    for workspace_path in retained:
        shutil.rmtree(workspace_path, ignore_errors=True)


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
    # The patch must target an owned workspace, not an arbitrary directory.
    with workspace(prefix="tanjiro-test-") as ws:
        shutil.copy2(fixture, ws / fixture.name)
        assert apply_patch_to_workspace(ws, patch) is True
        # Original fixture must be untouched.
        assert "undefined_symbol()" in fixture.read_text(encoding="utf-8")
        # Workspace copy must now define the symbol.
        patched = (ws / fixture.name).read_text(encoding="utf-8")
        assert "int undefined_symbol(void)" in patched


def test_apply_patch_refuses_unowned_directory(tmp_path):
    fixture = create_fixture(tmp_path)
    patch = candidate_patch(tmp_path)
    ws = tmp_path / "unowned"
    ws.mkdir()
    shutil.copy2(fixture, ws / fixture.name)
    before = (ws / fixture.name).read_text(encoding="utf-8")

    assert apply_patch_to_workspace(ws, patch) is False
    # The original-looking copy must be untouched.
    assert (ws / fixture.name).read_text(encoding="utf-8") == before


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
        "--- a/nonexistent.c\n+++ b/nonexistent.c\n@@ -1 +1 @@\n-foo\n+bar\n",
        encoding="utf-8",
    )
    result = session.run(fixture=fixture, patch=bad_patch)
    assert result.status == RemediationStatus.REJECTED
    assert result.after["status"] == "not_run"


def test_remediation_rejects_patch_that_does_not_fix(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    original = fixture.read_text(encoding="utf-8")
    # Applies cleanly but still leaves the undefined symbol unresolved.
    patch = _make_patch(tmp_path, original, original + "\n/* no real fix */\n")
    result = session.run(fixture=fixture, patch=patch)
    assert result.status == RemediationStatus.REJECTED
    assert result.before["status"] != "ok"
    assert result.after["status"] != "ok"


def test_remediation_rejects_fixture_that_passes_before(tmp_path):
    session = RemediationSession()
    fixture = tmp_path / "already-good.c"
    fixture.write_text("int main(void) { return 0; }\n", encoding="utf-8")
    original = fixture.read_text(encoding="utf-8")
    patch = _make_patch(
        tmp_path, original, original + "\n/* changed */\n", name=fixture.name
    )

    result = session.run(fixture=fixture, patch=patch)
    assert result.status == RemediationStatus.REJECTED
    assert "passed before" in result.detail
    assert result.after["status"] == "not_run"


def test_remediation_rejects_validate_cmd_that_ignores_fixture(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    patch = candidate_patch(tmp_path)
    # A command that ignores its argument would re-test the original, not the
    # patched copy, so it must be rejected rather than trusted.
    result = session.run(
        fixture=fixture,
        patch=patch,
        validate_cmd=["/bin/false"],
    )
    assert result.status == RemediationStatus.ERROR
    assert "does not reference the fixture" in result.detail


def test_remediation_runs_full_validate_command_on_patched_copy(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    original = fixture.read_text(encoding="utf-8")
    patch = _make_patch(tmp_path, original, _with_unused_symbol(original))

    out = tmp_path / "fixture.out"
    validate_cmd = [_compiler(), "-Wall", "-Werror", "-o", str(out), str(fixture)]
    result = session.run(fixture=fixture, patch=patch, validate_cmd=validate_cmd)

    # The synthesized after command used to drop -Wall/-Werror and falsely
    # report RESOLVED. The full command must run on the patched copy, so the
    # new warning fails validation instead.
    assert result.status != RemediationStatus.RESOLVED
    assert result.after["exit_code"] != 0


def test_remediation_flags_strict_regression(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    original = fixture.read_text(encoding="utf-8")
    patch = _make_patch(tmp_path, original, _with_unused_symbol(original))

    result = session.run(fixture=fixture, patch=patch)
    assert result.status == RemediationStatus.REGRESSION
    assert result.after["status"] == "ok"
    assert result.regression is not None
    assert result.regression["passed"] is False
    assert "-Werror" in result.regression["command"]


def test_remediation_resolves_failure_and_passes_regression(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    patch = candidate_patch(tmp_path)
    result = session.run(fixture=fixture, patch=patch)
    assert result.status == RemediationStatus.RESOLVED
    assert result.before["status"] != "ok"
    assert result.after["status"] == "ok"
    assert result.regression is not None
    assert result.regression["passed"] is True
    assert result.regression["exit_code"] == 0
    assert "-Werror" in result.regression["command"]


def test_remediation_persists_evidence_and_keeps_workspace(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    patch = candidate_patch(tmp_path)
    result = session.run(fixture=fixture, patch=patch)
    assert result.status == RemediationStatus.RESOLVED
    assert result.evidence_path is not None

    evidence_path = pathlib.Path(result.evidence_path)
    assert evidence_path.is_file()
    payload = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert payload["status"] == RemediationStatus.RESOLVED.value
    assert payload["before"]["status"] != "ok"
    assert payload["after"]["status"] == "ok"
    assert payload["regression"]["passed"] is True

    workspace_path = pathlib.Path(result.workspace_path)
    assert workspace_path.is_dir()
    # The retained workspace is owned (recoverable) and carries the audit
    # trail: evidence JSON, original source, and patched source.
    assert (workspace_path / workspaces.OWNER_FILE).is_file()
    assert (workspace_path / "evidence" / evidence_path.name).is_file()
    original_copy = workspace_path / "evidence" / "original" / fixture.name
    patched_copy = workspace_path / "evidence" / "patched" / fixture.name
    assert "undefined_symbol()" in original_copy.read_text(encoding="utf-8")
    assert "int undefined_symbol(void)" in patched_copy.read_text(encoding="utf-8")
    # The original fixture itself is untouched.
    assert "undefined_symbol()" in fixture.read_text(encoding="utf-8")


def test_remediation_preserves_original_source(tmp_path):
    session = RemediationSession()
    fixture = create_fixture(tmp_path)
    original = fixture.read_text(encoding="utf-8")
    patch = candidate_patch(tmp_path)
    session.run(fixture=fixture, patch=patch)
    assert fixture.read_text(encoding="utf-8") == original
