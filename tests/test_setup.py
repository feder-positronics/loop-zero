import os
import re
import subprocess
from pathlib import Path

SETUP = Path(__file__).resolve().parents[1] / "SETUP.md"


def setup_commands(shell, prefix, *, text=None):
    return next(block for block in re.findall(rf"```{shell}\n(.*?)```", (SETUP.read_text() if text is None else text), re.S)
                if block.startswith(prefix))


def test_agent_skill_links_install_and_upgrade_without_gnu_mv(tmp_path, fake_tool):
    fake_tool("mv", '[ "$1" != "-T" ] || exit 64\nexec /bin/mv "$@"\n')
    commands = setup_commands("sh", "CHECKOUT=").replace("/path/to/loop-zero-checkout", '"$CHECKOUT"')
    source = tmp_path / ".local/share/loopzero/source"
    first, second = tmp_path / "first checkout", tmp_path / "new checkout"
    for checkout in (first, second):
        skill = checkout / "core/skills/example"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        env = dict(os.environ, HOME=str(tmp_path), CHECKOUT=str(checkout))
        subprocess.run(["sh", "-ec", commands], env=env, check=True)
        assert source.readlink() == checkout
        for agent in (".agents", ".claude"):
            assert (tmp_path / agent / "skills/example").resolve(strict=True) == skill
        assert sorted(entry.name for entry in first.iterdir()) == ["core"]

    late = tmp_path / ".claude/skills/example"
    for blocked in (late, late.parent):
        late.unlink()
        if blocked != late:
            blocked.rmdir()
        blocked.touch()
        result = subprocess.run(["sh", "-ec", commands], env=dict(env, CHECKOUT=str(first)), capture_output=True, text=True, check=False)
        assert result.returncode and str(blocked) in result.stderr and source.readlink() == second
        assert blocked.is_file() and not blocked.is_symlink()


def test_api_key_permissions_without_gnu_stat(tmp_path, fake_tool):
    fake_tool("stat", '[ "$1" != "-c" ] || exit 64\nexec /usr/bin/stat "$@"\n')
    directory = tmp_path / ".config/typesafe"
    directory.mkdir(parents=True)
    directory.chmod(0o700)
    key = directory / "api-key"
    key.write_text("placeholder")
    key.chmod(0o600)
    commands = setup_commands("bash", 'test -r "$HOME/.config/typesafe/api-key"')
    env = dict(os.environ, HOME=str(tmp_path))
    for contents, code in (("placeholder", 0), ("", 1)):
        key.write_text(contents)
        result = subprocess.run(["bash", "-c", commands], env=env, capture_output=True, text=True, check=False)
        assert result.returncode == code
        assert result.stdout.splitlines() == ([f"700 {directory}", f"600 {key}"] if contents else [])
