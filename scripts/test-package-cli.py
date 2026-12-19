import argparse
import errno
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory


REPO = Path(__file__).resolve().parents[1]
TEMPLATES = REPO / "templates"
COMMANDS = {
    "node": ["node", str(REPO / "packages/npm/bin/cli.js")],
    "python": [sys.executable, "-m", "agent_memory_kit.cli"],
}


def isolated_env(home):
    return dict(
        os.environ,
        HOME=str(home),
        USERPROFILE=str(home),
        PYTHONPATH=str(REPO / "packages/python/src"),
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
    )


def test_cli(implementation):
    command = COMMANDS[implementation]
    with TemporaryDirectory(prefix="agent memory ") as directory:
        home = Path(directory)
        env = isolated_env(home)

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
        assert f"Memory store exists: false ({memory})" in run("status").splitlines()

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
        assert f"Memory store exists: true ({memory})" in status.splitlines()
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
            reject("status", reason=("symlink", "symbolic link", "reparse"))
            reject("doctor", reason=("symlink", "symbolic link", "reparse"))
            assert (saved_store / "_global/index.md").read_bytes() == saved_index
            memory.unlink()
        saved_store.rename(memory)

        global_dir = memory / "_global"
        saved_global = home / "saved global"
        global_dir.rename(saved_global)
        if make_symlink(global_dir, saved_global, directory=True):
            reject("sync", reason=("symlink", "symbolic link", "reparse"))
            reject("list", reason=("symlink", "symbolic link", "reparse"))
            assert (saved_global / "index.md").read_bytes() == saved_index
            global_dir.unlink()
        saved_global.rename(global_dir)

        linked_case = cases / "E-fffe-linked.md"
        if make_symlink(linked_case, outside):
            reject("search", "sentinel", reason=("symlink", "symbolic link", "reparse"))
            reject("doctor", reason=("symlink", "symbolic link", "reparse"))
            assert outside.read_bytes() == b"outside sentinel\n"
            linked_case.unlink()

        run("sync", *path_option)
        run("uninstall", *path_option, "--purge")
        assert not memory.exists(), "uninstall --purge left the memory store"
        assert default_target.read_bytes() == malformed
        assert extra_target.read_bytes() == b""
        assert not list(home.rglob(".agent-memory-*.tmp")), "CLI left staged files behind"

    print(f"{implementation} CLI tests passed")


def test_maintenance_cli(implementation):
    results = []
    with TemporaryDirectory(prefix="agent maintenance ") as directory:
        home = Path(directory)
        memory = home / ".agent-memory"
        env = isolated_env(home)

        def run(*args, code=0, compare=True):
            result = subprocess.run(
                [*COMMANDS[implementation], *args], cwd=home, env=env,
                capture_output=True, text=True, encoding="utf-8",
            )
            stdout = result.stdout.replace(str(home), "<HOME>")
            stderr = result.stderr.replace(str(home), "<HOME>")
            if compare:
                label = tuple(arg.replace(str(home), "<HOME>") for arg in args)
                results.append((label, result.returncode, stdout, stderr))
            assert result.returncode == code, (implementation, args, result.returncode, stdout, stderr)
            return stdout + stderr

        def snapshot():
            return {
                path.relative_to(home): path.read_bytes() if path.is_file() else None
                for path in home.rglob("*")
            }

        def create_scope(name, index):
            scope = memory / name
            (scope / "cases").mkdir(parents=True, exist_ok=True)
            (scope / "index.md").write_bytes(index)
            return scope

        bom = b"\xef\xbb\xbf"
        global_header = bom + b"# Global index\r\n"
        global_rows = (
            b"E001 | old-key | Legacy example\r\n"
            b"E-2bad | tool:code | stable | Existing global case"
        )
        alpha_row = b"E-2bad | runner:code | fresh, fixture | OnlyIndexBeacon"
        alpha_case_bytes = (
            bom + b"# E-2bad: Colliding case\r\n- Scope: alpha-work\r\n"
            b"## Fix\r\nSphinx Payload.\r\n"
        )
        zeta_row = b"E003 | another-key | Move without collision\r\n"
        zeta_case_bytes = bom + b"# E003: Simple move\r\n- Scope: zeta-work\r\n"

        for args in ((), ("help",), ("--help",), ("-h",)):
            help_text = run(*args)
            for option in (
                "init", "sync", "status", "list", "search", "doctor", "promote", "uninstall",
                "help", "--path", "--scope", "--create-dirs", "--purge",
            ):
                assert option in help_text, (option, help_text)
        assert run("list").strip() == "No scopes found."
        assert run("list", "--scope", "alpha-work").strip() == "No scopes found."
        assert run("search", "needle").strip() == "No matches found"
        assert "Memory store exists: false (<HOME>" in run("status")
        assert not memory.exists(), "Inspection created a memory store"

        run("init", compare=False)
        global_scope = create_scope("_global", global_header + global_rows)
        global_index = global_scope / "index.md"
        global_legacy = global_scope / "cases/E001-legacy.md"
        global_collision = global_scope / "cases/E-2bad-existing.md"
        global_legacy.write_bytes(b"# E001: Legacy example\n- Scope: _global\n" + b"Fixture line\n" * 18)
        global_collision.write_bytes(b"# E-2bad: Existing global case\n- Scope: _global\n")
        zeta = create_scope("zeta-work", bom + b"# Zeta index\r\n" + zeta_row)
        create_scope("1-empty-work", b"# Empty index\n")
        alpha = create_scope("alpha-work", bom + b"# Alpha index\r\n" + alpha_row)
        alpha_case = alpha / "cases/E-2bad-colliding.md"
        alpha_case.write_bytes(alpha_case_bytes)
        zeta_case = zeta / "cases/E003-simple.md"
        zeta_case.write_bytes(zeta_case_bytes)

        hook = home / "custom hook.md"
        hook.write_bytes(bom + b"<!-- AGENT-MEMORY:START -->\r\nHook\r\n<!-- AGENT-MEMORY:END -->\r\n")
        hook_option = ("--path", str(hook))
        before_inspection = snapshot()
        status = run("status", *hook_option).splitlines()
        assert status[0].startswith("Memory store exists: true (<HOME>")
        assert status[1:6] == [
            "Scopes:", "  _global: 2 case(s)", "  1-empty-work: 0 case(s)",
            "  alpha-work: 1 case(s)", "  zeta-work: 1 case(s)",
        ]
        assert any(line.startswith("[HOOKED]") and line.endswith(hook.name) for line in status)
        listed = run("list").splitlines()
        assert listed == [
            "_global:", "  E001 | old-key | Legacy example",
            "  E-2bad | tool:code | stable | Existing global case",
            "1-empty-work:", "  No indexed cases.", "alpha-work:", "  " + alpha_row.decode(),
            "zeta-work:", "  " + zeta_row.decode().strip(),
        ]
        assert run("list", "--scope", "alpha-work").splitlines() == ["alpha-work:", "  " + alpha_row.decode()]
        assert run("list", "--scope=1-empty-work").splitlines() == ["1-empty-work:", "  No indexed cases."]
        assert run("search", "onlyINDEXbeacon").strip() == "alpha-work | " + alpha_row.decode()
        assert run("search", "sPhInX pAyLoAd", "--scope", "alpha-work").strip() == (
            "alpha-work | " + alpha_row.decode()
        )
        assert run("search", "SPHINX", "--scope", "_global").strip() == "No matches found"
        assert run("search", "does not exist").strip() == "No matches found"
        for args in (("search",), ("search", "needle", "--scope"), ("status", "--path")):
            assert run(*args, code=2).strip()
        assert run("doctor", *hook_option).strip() == "No issues found."
        assert snapshot() == before_inspection, "Inspection modified the store or hook files"

        moved = run("promote", "zeta-work", "E003")
        assert moved.strip() == "Promoted zeta-work/E003 to _global/E003."
        assert not zeta_case.exists()
        assert (zeta / "index.md").read_bytes() == bom + b"# Zeta index\r\n"
        assert (global_scope / "cases/E003-simple.md").read_bytes() == zeta_case_bytes.replace(b"zeta-work", b"_global")
        assert global_index.read_bytes().startswith(global_header + global_rows + b"\r\n" + zeta_row.rstrip())

        alpha_index = alpha / "index.md"
        saved_alpha_index = alpha_index.read_bytes()
        alpha_index.write_bytes(saved_alpha_index + b"\r\n" + alpha_row + b"\r\n")
        saved_state = snapshot()
        duplicate_rows = run("promote", "alpha-work", "E-2bad", code=1)
        assert "Ambiguous source" in duplicate_rows and "Run agent-memory doctor to resolve the ambiguity." in duplicate_rows
        assert snapshot() == saved_state, "Promotion changed files despite duplicate source rows"
        alpha_index.write_bytes(saved_alpha_index)

        duplicate_case = alpha / "cases/E-2bad-duplicate.md"
        duplicate_case.write_bytes(alpha_case_bytes)
        saved_state = snapshot()
        duplicate_files = run("promote", "alpha-work", "E-2bad", code=1)
        assert "Ambiguous source" in duplicate_files and "Run agent-memory doctor to resolve the ambiguity." in duplicate_files
        assert snapshot() == saved_state, "Promotion changed files despite duplicate source cases"
        duplicate_case.unlink()

        before_rejections = snapshot()
        for slug in ("_global", "../alpha-work", "alpha-work/../../bad", r"..\alpha-work", str(alpha), ".", "..", "alpha-work\n"):
            assert "Invalid usage" in run("promote", slug, "E-2bad", code=2)
        assert "Invalid usage" in run("promote", "alpha-work", "../E001", code=2)
        assert snapshot() == before_rejections, "Invalid promotion input modified the store"

        existing_global = global_collision.read_bytes()
        global_collision.unlink()
        remapped = run("promote", "alpha-work", "E-2bad", compare=False)
        remap = re.search(r"Remapped ID E-2bad to (E-[0-9a-f]{4})\.", remapped)
        assert remap, remapped
        new_id = remap[1]
        assert new_id != "E-2bad"
        assert f"Promoted alpha-work/E-2bad to _global/{new_id}." in remapped
        assert not alpha_case.exists()
        assert alpha_index.read_bytes() == bom + b"# Alpha index\r\n"
        assert not global_collision.exists(), "Index-only collision overwrote the original case name"
        global_collision.write_bytes(existing_global)
        assert (global_scope / f"cases/{new_id}-colliding.md").read_bytes() == (
            alpha_case_bytes.replace(b"# E-2bad:", f"# {new_id}:".encode()).replace(b"alpha-work", b"_global")
        )
        assert global_index.read_bytes().decode("utf-8-sig").splitlines()[-1] == alpha_row.decode().replace("E-2bad", new_id, 1)
        assert run("doctor", *hook_option).strip() == "No issues found."

        file_collision = global_scope / "cases/E004-existing.md"
        file_collision.write_bytes(b"# E004: Existing case with no index row\n")
        file_clash = create_scope("file-clash", b"E004 | clash | Another case\n")
        (file_clash / "cases/E004-another.md").write_bytes(b"# E004: Another case\n- Scope: file-clash\n")
        remapped = run("promote", "file-clash", "E004", compare=False)
        remap = re.search(r"Remapped ID E004 to (E-[0-9a-f]{4})\.", remapped)
        assert remap, remapped
        assert file_collision.read_bytes() == b"# E004: Existing case with no index row\n"
        assert (global_scope / f"cases/{remap[1]}-another.md").is_file()
        file_collision.unlink()

        unhealthy_token = "ghp_" + "x" * 36
        unhealthy_path = r"C:\Users\fixture-user\fixture.txt"
        unhealthy_url = "https://fixture-user:fixture-password@example.test"
        unhealthy_key = "-----BEGIN PRIVATE KEY-----"
        unhealthy = create_scope(
            "unhealthy", (
                "E-0001 | demo | x | Missing case\n"
                "E-0002 | demo | x | First row\n"
                "E-0002 | demo | x | Duplicate row\n"
                f"E-0003 | demo | x | {unhealthy_token}\n"
            ).encode(),
        )
        (unhealthy / "cases/E-0002-long.md").write_bytes(("fixture line\n" * 21).encode())
        (unhealthy / "cases/E-0002-duplicate.md").write_bytes(b"# E-0002: Duplicate\n")
        (unhealthy / "cases/E-0003-path.md").write_bytes(
            f"Fixture: {unhealthy_path}\nPOSIX: /home/fixture-user/file\n{unhealthy_url}\n{unhealthy_key}\n".encode()
        )
        (unhealthy / "cases/E-0004-orphan.md").write_bytes(b"# E-0004: Orphan\n")
        malformed = b"<!-- AGENT-MEMORY:START -->\r\nUnmatched\r\n"
        hook.write_bytes(malformed)
        (memory / "README.md").unlink()
        saved_state = snapshot()
        issues = run("doctor", *hook_option, code=1)
        for diagnostic in (
            "Missing README.md", "Missing case file for E-0001 in unhealthy",
            "Duplicate index ID E-0002 in unhealthy", "Duplicate case ID E-0002 in unhealthy",
            "Orphan case file unhealthy/cases/E-0004-orphan.md",
            "unhealthy/cases/E-0002-long.md exceeds 20 lines (21)",
            "Potential unredacted token in unhealthy/index.md:4",
            "Potential unredacted home path in unhealthy/cases/E-0003-path.md:1",
            "Potential unredacted home path in unhealthy/cases/E-0003-path.md:2",
            "Potential unredacted credential in unhealthy/cases/E-0003-path.md:3",
            "Potential unredacted private key in unhealthy/cases/E-0003-path.md:4",
            "Malformed hook markers in <HOME>",
        ):
            assert f"Issue: {diagnostic}" in issues, (diagnostic, issues)
        for redacted in (unhealthy_token, unhealthy_path, unhealthy_url, unhealthy_key, "/home/fixture-user/file"):
            assert redacted not in issues, issues
        assert run("search", "Orphan", "--scope", "unhealthy").strip() == (
            "unhealthy | E-0004 | Case file: E-0004-orphan.md"
        )
        assert snapshot() == saved_state, "Doctor changed an unhealthy store or malformed hook"
        assert not list(home.rglob(".agent-memory-*.tmp")), "Maintenance left staged files behind"

    print(f"{implementation} maintenance CLI tests passed")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("implementation", nargs="?", choices=("node", "python"))
    selected = parser.parse_args().implementation
    parity = []
    for implementation in (selected,) if selected else ("node", "python"):
        test_cli(implementation)
        parity.append(test_maintenance_cli(implementation))
    if len(parity) == 2:
        node, python = parity
        assert len(node) == len(python)
        for node_result, python_result in zip(node, python):
            assert node_result == python_result, (node_result, python_result)
        print("Node and Python maintenance CLI output parity passed")
