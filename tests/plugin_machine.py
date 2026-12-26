from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]


def project_version() -> str:
    version: str = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["version"]
    return version


_PLUGIN_PARTS = (
    "scripts",
    "hooks",
    "src",
    "shared",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
)

_SYSTEM_TOOLS = (
    "rsync",
    "uname",
    "dirname",
    "rm",
    "mkdir",
    "cat",
    "chmod",
    "env",
    "sh",
    "sips",
    "sw_vers",
    "cut",
    "ls",
)

_SHIM = """#!{python}
import sys
from pathlib import Path
sys.path.insert(0, {src!r})
from deckmate import identity
from deckmate.install import installer
identity.LEGACY_TMP_PATHS = (Path({scratch!r}) / "legacy",)
installer.{entry}()
"""

_FAKE_UV = """#!/bin/sh
[ "$1" = sync ] || exit 0
while [ $# -gt 0 ]; do [ "$1" = --project ] && project=$2; shift; done
bin="$project/.venv/bin"
mkdir -p "$bin"
printf '#!/bin/sh\\n' > "$bin/deckmate-tracker"
printf '#!/bin/sh\\n' > "$bin/deckmate"
cat {shims}/install > "$bin/deckmate-install"
cat {shims}/uninstall > "$bin/deckmate-uninstall"
chmod +x "$bin"/*
"""

_FAKE_LAUNCHCTL = '#!/bin/sh\n[ "$1" = print ] && exit 113\nexit 0\n'


@dataclass
class Plugin:
    scratch: Path
    plugin_root: Path | None = None
    missing: set[str] = field(default_factory=set)
    result: subprocess.CompletedProcess[str] | None = None
    codex_before: bytes = b""
    state: Path | None = None
    hooks_file: dict[str, Any] = field(default_factory=dict)

    @property
    def home(self) -> Path:
        return self.scratch / "home"

    @property
    def stable(self) -> Path:
        return self.home / ".local" / "share" / "deckmate"

    @property
    def agents(self) -> Path:
        return self.home / "Library" / "LaunchAgents"

    @property
    def settings(self) -> Path:
        return self.home / ".claude" / "settings.json"


def copy_plugin(ctx: Plugin, folder: str) -> None:
    root = ctx.scratch / folder
    for part in _PLUGIN_PARTS:
        source = REPO / part
        if source.is_dir():
            ignore = shutil.ignore_patterns("__pycache__")
            shutil.copytree(source, root / part, ignore=ignore, symlinks=True)
        else:
            root.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, root / part)
    ctx.plugin_root = root


def _tools(ctx: Plugin) -> str:
    fake, system, shims = ctx.scratch / "fake-bin", ctx.scratch / "sys-bin", ctx.scratch / "shims"
    for folder in (fake, system, shims):
        folder.mkdir(exist_ok=True)
    src = str(ctx.stable / "src")
    for entry, name in (("main", "install"), ("uninstall", "uninstall")):
        shim = _SHIM.format(python=sys.executable, src=src, scratch=str(ctx.scratch), entry=entry)
        (shims / name).write_text(shim)
    stand_ins = {
        "uv": _FAKE_UV.format(shims=shims),
        "launchctl": _FAKE_LAUNCHCTL,
        "jq": "#!/bin/sh\nexit 0\n",
        "xcode-select": "#!/bin/sh\necho /Library/Developer/CommandLineTools\n",
    }
    if "Xcode command line tools" in ctx.missing:
        stand_ins["xcode-select"] = "#!/bin/sh\necho 'unable to get active developer dir' >&2\n"
        stand_ins["xcode-select"] += "exit 2\n"
    for name, body in stand_ins.items():
        if name in ctx.missing:
            continue
        (fake / name).write_text(body)
        (fake / name).chmod(0o755)
    for tool in _SYSTEM_TOOLS:
        found = shutil.which(tool, path="/usr/bin:/bin")
        assert found is not None, tool
        link = system / tool
        if not link.exists():
            link.symlink_to(found)
    return f"{fake}:{system}"


def plugin_sh(ctx: Plugin, *args: str) -> subprocess.CompletedProcess[str]:
    assert ctx.plugin_root is not None
    env = {"HOME": str(ctx.home), "PATH": _tools(ctx), "CLAUDE_PLUGIN_ROOT": str(ctx.plugin_root)}
    return subprocess.run(
        [str(ctx.plugin_root / "scripts" / "plugin.sh"), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
