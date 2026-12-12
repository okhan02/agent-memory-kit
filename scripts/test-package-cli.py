import argparse
import errno
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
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

        def reject(*args, reason):
            result = subprocess.run(
                [*command, *args], cwd=home, env=env, capture_output=True,
                text=True, encoding="utf-8",
            )
            assert result.returncode != 0, f"Unexpected success for {args}"
            diagnostic = (result.stdout + result.stderr).lower()
            assert any(word in diagnostic for word in reason), diagnostic

        def template(name):
            return (TEMPLATES / name).read_text(encoding="utf-8").strip() + "\n"

        def snapshot():
            return {path: path.read_bytes() for path in home.rglob("*") if path.is_file()}

        memory = home / ".agent-memory"
        protocol = memory / "MEMORY_PROTOCOL.md"
        readme = memory / "README.md"
        index = memory / "_global/index.md"
        cases = memory / "_global/cases"
        legacy_case = cases / "E001-legacy.md"
        default_target = home / ".codex/AGENTS.md"
        extra_relative = "custom folder/règles_日本語/AGENTS.md"
        extra_target = home / extra_relative
        path_option = ("--path", f"~/{extra_relative}")
        start = "<!-- AGENT-MEMORY:START -->"
        end = "<!-- AGENT-MEMORY:END -->"
        user_rules = "# Existing user rules\n"

        for flag in ("--help", "-h"):
            assert "usage:" in run(flag).lower(), f"Missing usage text for {flag}"
        assert not memory.exists(), "Help created a memory store"
        assert "memory store exists: false" in run("status").lower()

        with ThreadPoolExecutor(max_workers=4) as executor:
            for result in executor.map(run, ("init",) * 4):
                assert result, "Concurrent init produced no output"
        assert cases.is_dir(), "init did not create the cases directory"
        assert index.read_text(encoding="utf-8").splitlines() == [
            "# Global Error Index",
            "# Format: ID | Tool/Code | Keywords | Short Symptom",
        ]
        assert protocol.read_text(encoding="utf-8") == template("MEMORY_PROTOCOL.md")
        assert readme.read_text(encoding="utf-8") == template("README.md")

        protocol.write_text("# Protocol v1\n", encoding="utf-8")
        readme.write_text("# README v1\n", encoding="utf-8")
        legacy_case.write_bytes(b"# E001: Legacy case\nRecorded fix.\n")
        index.write_bytes(index.read_bytes() + b"E001 | test | legacy | Fixture\n")
        saved_case = legacy_case.read_bytes()
        saved_index = index.read_bytes()
        default_target.parent.mkdir()
        default_target.write_text(
            f"{user_rules}{start}\nLegacy hook\n{end}\nAfter hook\n",
            encoding="utf-8",
        )
        preserved_rules = user_rules + "After hook\n"
        before_init = snapshot()
        run("init")
        assert snapshot() == before_init, "Repeated init changed existing files"

        run("sync", *path_option)
        assert protocol.read_text(encoding="utf-8") == template("MEMORY_PROTOCOL.md")
        assert readme.read_text(encoding="utf-8") == template("README.md")
        assert legacy_case.read_bytes() == saved_case, "sync changed the legacy case"
        assert index.read_bytes() == saved_index, "sync changed the legacy index"
        hook = template("hook-block.md")
        assert default_target.read_text(encoding="utf-8") == hook + "\n" + preserved_rules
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
        assert default_target.read_text(encoding="utf-8") == preserved_rules
        assert extra_target.read_bytes() == b""
        assert f"[PLAIN ] {extra_target}" in run("status", *path_option).splitlines()

        # Uninstall left an existing zero-byte file. Sync must install a hook there.
        malformed = f"  Before\r\n{end}\r\nBetween\r\n{start}\r\nKeep these rules  ".encode("utf-8")
        default_target.write_bytes(malformed)
        run("sync", *path_option)
        assert extra_target.read_text(encoding="utf-8") == hook
        assert default_target.read_bytes().endswith(malformed)
        assert default_target.read_bytes().count(start.encode()) == 2
        before_resync = snapshot()
        run("sync", *path_option)
        assert snapshot() == before_resync, "Resync changed a config with unmatched markers"
        run("uninstall", *path_option)
        assert default_target.read_bytes() == malformed, "Uninstall changed unmatched marker text"
        assert extra_target.read_bytes() == b""
        assert f"[PLAIN ] {default_target}" in run("status").splitlines()

        # Removing only the inner pair would turn the outer markers into a new pair.
        ambiguous = f"{start}\nUser text\n{start}\nInner text\n{end}\nMore user text\n{end}\n"
        extra_target.write_bytes(ambiguous.encode("utf-8"))
        run("sync", *path_option)
        before_resync = snapshot()
        run("sync", *path_option)
        assert snapshot() == before_resync, "Resync changed an ambiguous nested section"
        run("uninstall", *path_option)
        assert extra_target.read_bytes() == ambiguous.encode("utf-8")
        extra_target.write_bytes(b"")

        for protected in (index, legacy_case):
            reject("sync", "--path", str(protected), reason=("store", ".agent-memory"))
            reject("uninstall", "--path", str(protected), reason=("store", ".agent-memory"))
        assert index.read_bytes() == saved_index
        assert legacy_case.read_bytes() == saved_case

        def make_symlink(link, target, *, directory=False):
            try:
                link.symlink_to(target, target_is_directory=directory)
            except OSError as error:
                if error.errno in (errno.EACCES, errno.EPERM) or getattr(error, "winerror", None) == 1314:
                    print(f"{implementation} CLI symlink check skipped for {link.name}: {error}")
                    return False
                raise
            return True

        outside = home / "outside.md"
        outside.write_bytes(b"outside sentinel\n")
        protocol.unlink()
        if make_symlink(protocol, outside):
            for command_name in ("init", "sync"):
                reject(command_name, reason=("symlink", "symbolic link", "reparse"))
            assert protocol.is_symlink()
            assert outside.read_bytes() == b"outside sentinel\n"
            protocol.unlink()
        missing = home / "missing.md"
        if make_symlink(protocol, missing):
            reject("sync", reason=("symlink", "symbolic link", "reparse"))
            assert protocol.is_symlink()
            assert not missing.exists(), "Sync followed a dangling link"
            protocol.unlink()
        alias = home / "alias.md"
        if make_symlink(alias, legacy_case):
            reject("sync", "--path", str(alias), reason=("store", ".agent-memory"))
            assert legacy_case.read_bytes() == saved_case
            alias.unlink()

        saved_store = home / "saved store"
        memory.rename(saved_store)
        if make_symlink(memory, saved_store, directory=True):
            reject("init", reason=("symlink", "symbolic link", "reparse"))
            assert (saved_store / "_global/index.md").read_bytes() == saved_index
            memory.unlink()
        saved_store.rename(memory)

        global_dir = memory / "_global"
        saved_global = home / "saved global"
        global_dir.rename(saved_global)
        if make_symlink(global_dir, saved_global, directory=True):
            reject("sync", reason=("symlink", "symbolic link", "reparse"))
            assert (saved_global / "index.md").read_bytes() == saved_index
            global_dir.unlink()
        saved_global.rename(global_dir)

        run("sync", *path_option)
        run("uninstall", *path_option, "--purge")
        assert not memory.exists(), "uninstall --purge left the memory store"
        assert default_target.read_bytes() == malformed
        assert extra_target.read_bytes() == b""
        assert not list(home.rglob(".agent-memory-*.tmp")), "CLI left staged files behind"

    print(f"{implementation} CLI tests passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("implementation", nargs="?", choices=("node", "python"))
    selected = parser.parse_args().implementation
    for implementation in (selected,) if selected else ("node", "python"):
        test_cli(implementation)
