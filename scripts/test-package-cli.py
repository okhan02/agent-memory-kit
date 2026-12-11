import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


REPO = Path(__file__).resolve().parents[1]
TEMPLATES = REPO / "templates"


def test_cli(implementation):
    command = {
        "node": ["node", str(REPO / "packages/npm/bin/cli.js")],
        "python": [sys.executable, "-m", "agent_memory_kit.cli"],
    }[implementation]

    with TemporaryDirectory(prefix="agent memory ") as directory:
        home = Path(directory)
        env = dict(
            os.environ,
            HOME=str(home),
            USERPROFILE=str(home),
            PYTHONPATH=str(REPO / "packages/python/src"),
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONUTF8="1",
        )

        def run(*args):
            result = subprocess.run(
                [*command, *args], cwd=home, env=env, check=True,
                stdout=subprocess.PIPE, text=True, encoding="utf-8",
            )
            return result.stdout

        def template(name):
            return (TEMPLATES / name).read_text(encoding="utf-8").strip() + "\n"

        def snapshot():
            return {path: path.read_bytes() for path in home.rglob("*") if path.is_file()}

        memory = home / ".agent-memory"
        protocol = memory / "MEMORY_PROTOCOL.md"
        index = memory / "_global/index.md"
        cases = memory / "_global/cases"
        legacy_case = cases / "E001-legacy.md"
        default_target = home / ".codex/AGENTS.md"
        extra_relative = "custom folder/nested/AGENTS.md"
        extra_target = home / extra_relative
        path_option = ("--path", f"~/{extra_relative}")
        user_rules = "# Existing user rules\n"

        for flag in ("--help", "-h"):
            assert "usage:" in run(flag).lower(), f"Missing usage text for {flag}"
        assert not memory.exists(), "Help created a memory store"
        assert "memory store exists: false" in run("status").lower()

        run("init")
        assert cases.is_dir(), "init did not create the cases directory"
        assert index.is_file(), "init did not create the index"
        assert protocol.read_text(encoding="utf-8") == template("MEMORY_PROTOCOL.md")
        assert (memory / "README.md").read_text(encoding="utf-8") == template("README.md")

        protocol.write_text("# Protocol v1\n", encoding="utf-8")
        legacy_case.write_bytes(b"# E001: Legacy case\nRecorded fix.\n")
        index.write_bytes(index.read_bytes() + b"E001 | test | legacy | Fixture\n")
        saved_case = legacy_case.read_bytes()
        saved_index = index.read_bytes()
        default_target.parent.mkdir()
        default_target.write_text(
            "<!-- AGENT-MEMORY:START -->\nLegacy hook\n<!-- AGENT-MEMORY:END -->\n\n"
            + user_rules,
            encoding="utf-8",
        )

        run("sync", *path_option)
        assert protocol.read_text(encoding="utf-8") == template("MEMORY_PROTOCOL.md")
        assert legacy_case.read_bytes() == saved_case, "sync changed the legacy case"
        assert index.read_bytes() == saved_index, "sync changed the legacy index"
        hook = template("hook-block.md")
        assert default_target.read_text(encoding="utf-8") == hook + "\n" + user_rules
        assert not extra_target.parent.exists(), "sync created a directory without --create-dirs"

        run("sync", *path_option, "--create-dirs")
        assert extra_target.read_text(encoding="utf-8") == hook
        synced = snapshot()
        run("sync", *path_option, "--create-dirs")
        assert snapshot() == synced, "Repeated sync changed file contents"

        status = run("status", *path_option)
        assert "memory store exists: true" in status.lower()
        assert f"[HOOKED] {default_target}" in status.splitlines()
        assert f"[HOOKED] {extra_target}" in status.splitlines()

        run("uninstall", *path_option)
        assert legacy_case.read_bytes() == saved_case, "uninstall removed or changed the legacy case"
        assert index.read_bytes() == saved_index, "uninstall removed or changed the legacy index"
        assert default_target.read_text(encoding="utf-8") == user_rules
        assert extra_target.read_bytes() == b""
        assert f"[PLAIN ] {extra_target}" in run("status", *path_option).splitlines()

        run("sync", *path_option)
        run("uninstall", *path_option, "--purge")
        assert not memory.exists(), "uninstall --purge left the memory store"
        assert default_target.read_text(encoding="utf-8") == user_rules
        assert extra_target.read_bytes() == b""

    print(f"{implementation} CLI tests passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("implementation", choices=("node", "python"))
    test_cli(parser.parse_args().implementation)
