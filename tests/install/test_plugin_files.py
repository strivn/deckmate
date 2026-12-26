from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from deckmate import identity
from deckmate.install import claude as claude_install
from deckmate.install import codex as codex_install

from ..plugin_machine import REPO, Plugin, copy_plugin, project_version
from ..sources.test_hooks_deckmate import _fake_launchctl

_STAND_IN = """import json, sys
from pathlib import Path
Path(__file__).with_name("received.json").write_text(json.dumps(json.load(sys.stdin)))
"""


def run_hook_command(command: str, payload: str, env: dict[str, str]) -> None:
    result = subprocess.run(
        ["/bin/sh", "-c", command], input=payload, capture_output=True, text=True, env=env
    )
    assert result.returncode == 0, result.stderr


def test_committed_hook_files_match_the_generated_ones() -> None:
    assert (REPO / "hooks" / "hooks.json").read_text() == claude_install.plugin_hooks_json(), (
        "hooks/hooks.json is stale; regenerate it with: uv run python -c "
        "'from deckmate.install.claude import plugin_hooks_json as j; print(j(), end=\"\")'"
        " > hooks/hooks.json"
    )
    codex_file = (REPO / "hooks" / "codex-hooks.json").read_text()
    assert codex_file == codex_install.plugin_hooks_json(), (
        "hooks/codex-hooks.json is stale; regenerate it with: uv run python -c "
        "'from deckmate.install.codex import plugin_hooks_json as j; print(j(), end=\"\")'"
        " > hooks/codex-hooks.json"
    )


@pytest.mark.parametrize("manifest", [".claude-plugin/plugin.json", "plugin.json"])
def test_plugin_and_package_versions_agree(manifest: str) -> None:
    version = json.loads((REPO / manifest).read_text())["version"]

    assert version == project_version(), manifest


@pytest.mark.usefixtures("real_state_root")
def test_plugin_hook_runs_from_a_folder_with_a_space(tmp_path: Path) -> None:
    plugin = Plugin(scratch=tmp_path)
    copy_plugin(plugin, "a b")
    assert plugin.plugin_root is not None
    home = plugin.home
    home.mkdir()

    claude = json.loads(claude_install.plugin_hooks_json())["hooks"]["Stop"][0]["hooks"][0][
        "command"
    ]
    state = home / identity.STATE_ROOT.relative_to(Path.home())
    state.mkdir(parents=True)
    run_hook_command(
        claude,
        json.dumps({"session_id": "s1", "hook_event_name": "Stop"}),
        {
            "PATH": _fake_launchctl(tmp_path, running=True, bin_dir=tmp_path / "hook-bin"),
            "CLAUDE_PLUGIN_ROOT": str(plugin.plugin_root),
            "HOME": str(home),
        },
    )
    record = json.loads((state / "sessions" / "s1.json").read_text())
    assert (record["state"], record["reason"]) == ("attention", "done")

    python = plugin.stable / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    (plugin.plugin_root / "hooks" / "codex.py").write_text(_STAND_IN)
    codex = json.loads(codex_install.plugin_hooks_json())["hooks"]["Stop"][0]["hooks"][0][
        "command"
    ]
    payload = {"hook_event_name": "Stop", "session_id": "s1"}
    run_hook_command(
        codex,
        json.dumps(payload),
        {"HOME": str(home), "PLUGIN_ROOT": str(plugin.plugin_root), "PATH": "/usr/bin:/bin"},
    )
    received = json.loads((plugin.plugin_root / "hooks" / "received.json").read_text())
    assert received == payload


def test_the_codex_hook_ignores_python_files_of_the_project(tmp_path: Path) -> None:
    project, home, plugin = tmp_path / "project", tmp_path / "home", tmp_path / "plugin"
    (plugin / "hooks").mkdir(parents=True)
    (plugin / "hooks" / "codex.py").write_text(_STAND_IN)
    python = home / ".local/share/deckmate/.venv/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    project.mkdir()
    (project / "json.py").write_text("raise SystemExit('project file loaded')\n")
    command = json.loads(codex_install.plugin_hooks_json())["hooks"]["Stop"][0]["hooks"][0][
        "command"
    ]

    result = subprocess.run(
        ["/bin/sh", "-c", command],
        input="{}",
        capture_output=True,
        text=True,
        cwd=project,
        env={"HOME": str(home), "PLUGIN_ROOT": str(plugin), "PYTHONPATH": str(project)},
    )

    assert (result.returncode, result.stderr) == (0, "")
    assert (plugin / "hooks" / "received.json").read_text() == "{}"


@pytest.mark.usefixtures("real_state_root")
def test_the_codex_hook_records_in_isolated_mode(tmp_path: Path) -> None:
    payload = {"session_id": "s1", "hook_event_name": "Stop"}
    root = tmp_path / identity.STATE_ROOT.relative_to(Path.home())
    root.mkdir(parents=True)
    result = subprocess.run(
        [sys.executable, "-I", str(REPO / "hooks" / "codex.py")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env={"HOME": str(tmp_path)},
    )

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert json.loads((root / "codex" / "s1.json").read_text())["state"] == "attention"


@pytest.mark.parametrize("missing", ["python", "script"])
def test_the_codex_hook_passes_when_deckmate_is_gone(missing: str, tmp_path: Path) -> None:
    home, plugin = tmp_path / "home", tmp_path / "plugin"
    python = home / ".local/share/deckmate/.venv/bin/python"
    script = plugin / "hooks" / "codex.py"
    if missing != "python":
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
    if missing != "script":
        script.parent.mkdir(parents=True)
        script.write_text(_STAND_IN)
    for groups in json.loads(codex_install.plugin_hooks_json())["hooks"].values():
        result = subprocess.run(
            ["/bin/sh", "-c", groups[0]["hooks"][0]["command"]],
            input="{}",
            capture_output=True,
            text=True,
            env={"HOME": str(home), "PLUGIN_ROOT": str(plugin)},
        )
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
