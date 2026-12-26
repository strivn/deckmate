from __future__ import annotations

import re
from pathlib import Path

COMMANDS = Path(__file__).resolve().parents[2] / "commands"

_USER_TEXT = re.compile(r"\$(ARGUMENTS|\d)")


_SHELL_SPAN = re.compile(r"!`[^`]*`")


def _shell_lines(markdown: str) -> list[str]:
    lines: list[str] = []
    in_shell_block = False
    for line in markdown.splitlines():
        if in_shell_block:
            in_shell_block = not line.startswith("```")
            if in_shell_block:
                lines.append(line)
        elif line.startswith("```!"):
            in_shell_block = True
        else:
            lines.extend(_SHELL_SPAN.findall(line))
    return lines


def test_no_command_file_interpolates_arguments_into_a_shell() -> None:
    files = sorted(COMMANDS.glob("*.md"))
    assert files, "no command files found"

    offending = [
        f"{path.name}: {line}"
        for path in files
        for line in _shell_lines(path.read_text())
        if _USER_TEXT.search(line)
    ]

    assert offending == []


_SCRIPT = '"${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh"'


def _header(markdown: str) -> dict[str, str]:
    lines = markdown.split("---\n")[1].splitlines()
    return dict(line.split(": ", 1) for line in lines)


def test_each_command_pre_approves_only_its_own_subcommand() -> None:
    for path in sorted(COMMANDS.glob("*.md")):
        text = path.read_text()
        allowed = re.findall(r"Bash\((.*?)\)", _header(text)["allowed-tools"])
        assert allowed, path.name
        for command in allowed:
            words = command.removeprefix(f"{_SCRIPT} ").removeprefix("report ").split()
            assert words[0] == path.stem, path.name
            assert "*" not in command, path.name
        for line in _shell_lines(text):
            assert line.strip("!`") in allowed, path.name
            assert line.startswith(f"!`{_SCRIPT} report "), path.name


def test_only_the_user_starts_setup_and_uninstall() -> None:
    marked = {
        path.stem
        for path in COMMANDS.glob("*.md")
        if _header(path.read_text()).get("disable-model-invocation") == "true"
    }
    assert marked == {"setup", "uninstall"}


def test_the_manage_skill_names_the_script_by_its_full_path() -> None:
    skill = COMMANDS.parent / "skills" / "manage" / "SKILL.md"
    (script,) = re.findall(r'^`"\$\{CLAUDE_SKILL_DIR\}/(.*)"`$', skill.read_text(), re.MULTILINE)

    assert (skill.parent / script).resolve() == COMMANDS.parent / "scripts" / "plugin.sh"
    assert "`scripts/plugin.sh " not in skill.read_text()


def test_the_commands_that_build_the_dock_get_ten_minutes() -> None:
    for name in ("setup", "start"):
        text = (COMMANDS / f"{name}.md").read_text()
        assert "600000 ms" in text, name
        assert _shell_lines(text) == [], name
