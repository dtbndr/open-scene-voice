"""Detection: only a command the user installed counts."""

from tools_helper import fake_tool

from scenevoice.tools.detect import find_command


def test_security_write_outside_project_own_and_relative_path_entries_are_skipped(tmp_path, monkeypatch):
    own = tmp_path / "own-bin"
    fake_tool(own, "piper", "pass")
    fake_tool(tmp_path / "cwd", "piper", "pass")
    user = fake_tool(tmp_path / "user-bin", "piper", "pass")
    monkeypatch.chdir(tmp_path / "cwd")
    environ = {"PATH": f":.:{own}:{tmp_path / 'user-bin'}"}
    found = find_command("piper", environ, own_bin=own)
    assert (found.path, found.problem) == (user, None)


def test_p1_a_command_only_in_scenevoice_own_environment_is_not_available_and_says_so(tmp_path):
    # P1: the bundled copy never makes a local voice look available.
    own = tmp_path / "own-bin"
    fake_tool(own, "piper", "pass")
    found = find_command("piper", {"PATH": str(own)}, own_bin=own)
    assert found.path is None
    assert "own environment" in found.problem
