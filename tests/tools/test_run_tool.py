"""The tool runner: what a user-installed command is given, and what it may leave behind."""

import json
import subprocess
import sys

import pytest
from tools_helper import fake_tool
from tools_helper import tool_env as win_tool_env

from scenevoice.keys import KEY_NAMES
from scenevoice.tools.run import RUN_PREFIX, run_folder, run_tool


def test_security_write_outside_project_arguments_are_never_read_by_a_shell(tmp_path):
    tool = fake_tool(tmp_path / "bin", "echo-args", "print(repr(sys.argv[1:]))")
    hostile = "x; touch pwned $(touch pwned2)"
    result = run_tool([tool, hostile], environ=win_tool_env({}), cwd=tmp_path, timeout=30)
    assert result.stdout.decode().strip() == repr([hostile])
    assert not list(tmp_path.glob("pwned*"))


def test_security_write_outside_project_only_an_absolute_executable_runs(tmp_path, monkeypatch):
    fake_tool(tmp_path, "planted", "open('ran', 'w').close()")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError):
        run_tool(["./planted"], environ={}, cwd=tmp_path, timeout=30)
    assert not (tmp_path / "ran").exists()


def test_security_key_leak_the_child_gets_no_key_and_no_way_to_download(tmp_path):
    tool = fake_tool(tmp_path / "bin", "dump-env", "import json; print(json.dumps(dict(os.environ)))")
    environ = {name: "secret" for name in KEY_NAMES}
    environ.update(HOME="/h", NO_PROXY="*", no_proxy="*", HTTPS_PROXY="http://real.example:3128")
    seen = json.loads(run_tool([tool], environ=win_tool_env(environ), cwd=tmp_path, timeout=30).stdout)
    assert not set(KEY_NAMES) & set(seen)
    assert seen["HOME"] == "/h"
    assert seen["HF_HUB_OFFLINE"] == "1"
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        assert seen[name] == "http://127.0.0.1:9"
        if sys.platform != "win32":
            assert seen[name.lower()] == "http://127.0.0.1:9"
    assert "NO_PROXY" not in seen and "no_proxy" not in seen


def test_security_key_leak_tool_env_drops_all_no_proxy_case_variants_and_uses_uppercase_proxies_on_windows(monkeypatch):
    # Security (network/offline + key leak): all case variants of NO_PROXY and provider keys are
    # stripped; on Windows only uppercase proxy vars are set to avoid duplicate env block keys.
    from scenevoice.tools.run import tool_env

    run_mod = sys.modules["scenevoice.tools.run"]
    monkeypatch.setattr(run_mod.os, "name", "nt")
    environ = {
        "No_Proxy": "*",
        "NO_PROXY": "*",
        "no_proxy": "*",
        "http_proxy": "http://real:1",
        "Https_Proxy": "http://real:2",
        "all_proxy": "http://real:3",
        "openrouter_api_key": "secret",
    }
    env = tool_env(environ)
    assert not any(k.upper() == "NO_PROXY" for k in env)
    assert not any(k.upper() in KEY_NAMES for k in env)
    assert env["HTTP_PROXY"] == env["HTTPS_PROXY"] == env["ALL_PROXY"] == "http://127.0.0.1:9"
    assert not any(k != k.upper() and k.upper() in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"} for k in env)


def test_security_offline_download_prevention_tool_env_sets_transformers_offline():
    # P2 security (read/write outside workspace / offline download prevention): tool_env sets
    # TRANSFORMERS_OFFLINE=1 alongside HF_HUB_OFFLINE=1.
    from scenevoice.tools.run import tool_env

    env = tool_env({"HOME": "/h", "HF_HUB_OFFLINE": "0", "TRANSFORMERS_OFFLINE": "0"})
    assert env["HF_HUB_OFFLINE"] == "1"
    assert env["TRANSFORMERS_OFFLINE"] == "1"


def test_p1_tool_output_is_captured_never_inherited_and_the_excerpt_is_one_bounded_line(tmp_path, capfd):
    # P1: synth and align stdout stay empty.
    tool = fake_tool(
        tmp_path / "bin",
        "chatty",
        "print('Press Ctrl+D to stop'); print('first', file=sys.stderr)\n"
        "print('boom ' + 'x' * 5000, file=sys.stderr); sys.exit(3)",
    )
    result = run_tool([tool], environ=win_tool_env({}), cwd=tmp_path, timeout=30)
    assert capfd.readouterr() == ("", "")
    assert not result.ok
    assert "boom" in result.problem and "\n" not in result.problem and len(result.problem) <= 300


@pytest.mark.parametrize(
    ("body", "ok"),
    [
        ("open(sys.argv[1], 'w').write('audio')", True),
        ("open(sys.argv[1], 'w').close()", False),
        ("pass", False),
        ("open(sys.argv[1], 'w').write('audio'); sys.exit(1)", False),
    ],
)
def test_p1_success_is_exit_zero_and_a_non_empty_output(tmp_path, body, ok):
    # P1: an empty or missing audio file is never taken as a voiced scene.
    tool = fake_tool(tmp_path / "bin", "voice", body)
    output = tmp_path / "out.wav"
    result = run_tool([tool, str(output)], environ=win_tool_env({}), cwd=tmp_path, timeout=30, output=output)
    assert result.ok is ok


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="cmd.exe wrapper grandchild may hold run folder open after subprocess.run timeout on Windows",
)
def test_security_write_outside_project_the_run_folder_goes_on_timeout(tmp_path):
    tool = fake_tool(tmp_path / "bin", "slow", "open('partial', 'w').close(); time.sleep(30)")
    with run_folder(tmp_path) as folder:
        assert folder.parent == tmp_path and folder.name.startswith(RUN_PREFIX)
        result = run_tool([tool], environ={}, cwd=folder, timeout=2)
        assert (folder / "partial").exists()
    assert not result.ok
    assert not folder.exists()


def test_security_write_outside_project_the_run_folder_goes_on_interrupt(tmp_path, monkeypatch):
    calls = []

    def interrupted(*args, **kwargs):
        calls.append(args)
        raise KeyboardInterrupt

    monkeypatch.setattr(sys.modules["scenevoice.tools.run"].subprocess, "run", interrupted)
    with pytest.raises(KeyboardInterrupt), run_folder(tmp_path) as folder:
        run_tool([str(tmp_path / "tool")], environ={}, cwd=folder, timeout=2)
    assert calls and subprocess.run is interrupted
    assert not folder.exists()


def test_security_delete_outside_project_the_sweep_takes_only_prefixed_real_folders(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious").write_text("keep")
    project = tmp_path / "project"
    leftover = project / f"{RUN_PREFIX}old"
    leftover.mkdir(parents=True)
    (leftover / "inner-link").symlink_to(outside, target_is_directory=True)
    (project / f"{RUN_PREFIX}link").symlink_to(outside, target_is_directory=True)
    (project / "audio").mkdir()
    (project / "audio" / "scene-01.wav").write_text("keep")
    (project / f"{RUN_PREFIX}file").write_text("keep")
    with run_folder(project):
        pass
    assert not leftover.exists()
    assert (outside / "precious").read_text() == "keep"
    assert sorted(p.name for p in project.iterdir()) == [f"{RUN_PREFIX}file", f"{RUN_PREFIX}link", "audio"]
    assert (project / "audio" / "scene-01.wav").exists()
