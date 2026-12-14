"""Detection: only a command the user installed counts."""

import os

from tools_helper import fake_tool

from scenevoice.tools.detect import find_command


def test_security_write_outside_project_own_and_relative_path_entries_are_skipped(tmp_path, monkeypatch):
    own = tmp_path / "own-bin"
    fake_tool(own, "my-tool", "pass")
    fake_tool(tmp_path / "cwd", "my-tool", "pass")
    user = fake_tool(tmp_path / "user-bin", "my-tool", "pass")
    monkeypatch.chdir(tmp_path / "cwd")
    environ = {"PATH": os.pathsep.join(["", ".", str(own), str(tmp_path / "user-bin")])}
    found = find_command("my-tool", environ, own_bin=own)
    assert found.path is not None and os.path.normcase(found.path) == os.path.normcase(user) and found.problem is None


def test_p1_a_command_only_in_scenevoice_own_environment_is_not_available_and_says_so(tmp_path):
    # P1: the bundled copy never makes a local voice look available.
    own = tmp_path / "own-bin"
    fake_tool(own, "my-tool", "pass")
    found = find_command("my-tool", {"PATH": str(own)}, own_bin=own)
    assert found.path is None
    assert "own environment" in found.problem


def test_p1_find_command_windows_defaults_own_bin_to_scripts_and_resolves_case_insensitive_path(tmp_path, monkeypatch):
    # P1 + read/write outside workspace: Windows uses case-insensitive PATH, Scripts as own_bin,
    # and per-directory shutil.which(os.path.join(entry, name)) so os.curdir is never searched.
    import os
    import shutil
    import sys

    scripts = tmp_path / "venv" / "Scripts"
    user_bin = tmp_path / "user-bin"
    fake_tool(scripts, "my-tool", "pass")
    user = fake_tool(user_bin, "my-tool", "pass")

    detect_mod = sys.modules["scenevoice.tools.detect"]
    calls: list[tuple[str, str | None]] = []
    real_which = shutil.which

    def spy_which(cmd, mode=os.F_OK | os.X_OK, path=None):
        calls.append((cmd, path))
        return real_which(cmd, mode=mode, path=path)

    real_path_cls = type(tmp_path)

    monkeypatch.setattr(detect_mod, "Path", real_path_cls)
    monkeypatch.setattr(detect_mod.shutil, "which", spy_which)
    monkeypatch.setattr(detect_mod.sys, "prefix", str(tmp_path / "venv"))
    monkeypatch.setattr(detect_mod.os, "name", "nt")

    # Case-insensitive Path key finds user tool via per-directory path (never bare name)
    found = find_command("my-tool", {"Path": f"{scripts}{os.pathsep}{user_bin}"})
    assert found.path is not None and os.path.normcase(found.path) == os.path.normcase(user) and found.problem is None
    assert calls and all(os.path.isabs(cmd) and p is None for cmd, p in calls)

    # Command only in Scripts is rejected as SceneVoice's own environment
    only_own = find_command("my-tool", {"Path": str(scripts)})
    assert only_own.path is None
    assert "own environment" in only_own.problem
