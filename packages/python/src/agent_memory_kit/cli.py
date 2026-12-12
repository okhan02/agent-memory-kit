from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import sys
from importlib import resources
from pathlib import Path
from tempfile import NamedTemporaryFile

START_MARKER = "<!-- AGENT-MEMORY:START -->"
END_MARKER = "<!-- AGENT-MEMORY:END -->"
MARKER_PATTERN = re.compile(rf"^({re.escape(START_MARKER)}|{re.escape(END_MARKER)})(?:\r?\n|$)", re.MULTILINE)
UTF8_BOM = "\ufeff"

def default_targets(home: Path) -> list[Path]:
    return [
        home / ".config" / "opencode" / "AGENTS.md",
        home / ".gemini" / "GEMINI.md",
        home / ".gemini" / "AGENTS.md",
        home / ".gemini" / "config" / "AGENTS.md",
        home / ".codex" / "AGENTS.md",
        home / ".claude" / "CLAUDE.md",
        home / ".pi" / "agent" / "AGENTS.md",
        home / ".codeium" / "windsurf" / "memories" / "global_rules.md",
    ]

def read_template(name: str) -> str:
    return (resources.files("agent_memory_kit.templates") / name).read_text(encoding="utf-8").strip()

def expand_user_path(raw: str, home: Path) -> Path:
    if raw == "~":
        return home
    if raw.startswith("~/") or raw.startswith("~\\"):
        return home / raw[2:]
    return Path(raw).absolute()

def validate_store_path(memory_root: Path, target: Path, *, directory: bool = False) -> os.stat_result | None:
    for candidate in (*reversed(target.parents), target):
        if not candidate.is_relative_to(memory_root):
            continue
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            return None
        is_reparse_point = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if stat.S_ISLNK(info.st_mode) or is_reparse_point:
            raise OSError(f"Refusing symlink or junction in the memory store: {candidate}")
        expected_type = stat.S_ISDIR if directory or candidate != target else stat.S_ISREG
        if not expected_type(info.st_mode):
            raise OSError(f"Unexpected file type in the memory store: {candidate}")
        if candidate == target:
            return info
    raise ValueError(f"Path is outside the memory store: {target}")

def atomic_write(
    target: Path, content: str, *, memory_root: Path | None = None, create_only: bool = False,
) -> bool:
    if memory_root is not None:
        existing = validate_store_path(memory_root, target)
    else:
        try:
            existing = target.stat()
        except FileNotFoundError:
            existing = None
    if create_only and existing is not None:
        return False

    staged = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=target.parent,
            prefix=".agent-memory-", suffix=".tmp", delete=False,
        ) as stream:
            staged = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if memory_root is not None:
            validate_store_path(memory_root, target)
        if create_only:
            try:
                # Publish the complete file only if another process has not already created it.
                os.link(staged, target)
            except FileExistsError:
                if memory_root is not None:
                    validate_store_path(memory_root, target)
                return False
        else:
            if existing is not None and os.name != "nt":
                staged.chmod(stat.S_IMODE(existing.st_mode))
            os.replace(staged, target)
            staged = None
        return True
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)

def write_if_missing(memory_root: Path, target: Path, content: str) -> None:
    if atomic_write(target, content, memory_root=memory_root, create_only=True):
        print(f"Created: {target}")
    else:
        print(f"Preserved existing: {target}")

def init_memory(memory_root: Path) -> None:
    cases = memory_root / "_global" / "cases"
    store_files = {
        memory_root / "README.md": read_template("README.md") + "\n",
        memory_root / "MEMORY_PROTOCOL.md": read_template("MEMORY_PROTOCOL.md") + "\n",
        memory_root / "_global" / "index.md": "# Global Error Index\n# Format: ID | Tool/Code | Keywords | Short Symptom\n",
    }
    validate_store_path(memory_root, cases, directory=True)
    for target in store_files:
        validate_store_path(memory_root, target)
    cases.mkdir(parents=True, exist_ok=True)
    for target, content in store_files.items():
        write_if_missing(memory_root, target, content)

def config_targets(memory_root: Path, targets: list[Path]) -> list[Path]:
    resolved_store = memory_root.resolve()
    try:
        store_info = resolved_store.stat()
    except FileNotFoundError:
        store_info = None

    def points_inside_store(candidate: Path) -> bool:
        if candidate.is_relative_to(resolved_store):
            return True
        if store_info is not None:
            # Catch aliases on case-insensitive filesystems even when resolution preserves spelling.
            for ancestor in (candidate, *candidate.parents):
                try:
                    if os.path.samestat(store_info, ancestor.stat()):
                        return True
                except FileNotFoundError:
                    continue
        return False

    resolved_targets = []
    for file_path in targets:
        absolute = Path(os.path.abspath(file_path))
        resolved = file_path.resolve()
        if (
            absolute.is_relative_to(memory_root)
            or points_inside_store(resolved)
            or points_inside_store(file_path.parent.resolve())
        ):
            raise OSError(f"Refusing hook target inside the memory store: {file_path}")
        resolved_targets.append(resolved)
    return list(dict.fromkeys(resolved_targets))

def read_config(file_path: Path) -> str:
    with file_path.open(encoding="utf-8", newline="") as stream:
        return stream.read()

def strip_hook(content: str) -> str:
    # Keep the BOM at the start of the file and match marker lines in either line ending style.
    bom = UTF8_BOM if content.startswith(UTF8_BOM) else ""
    body = content[len(bom):]
    pairs = []
    start = None
    first_unpaired_start = None
    last_unpaired_end = -1
    for marker in MARKER_PATTERN.finditer(body):
        if marker[1] == START_MARKER:
            if start is not None and first_unpaired_start is None:
                first_unpaired_start = start
            start = marker.start()
        elif start is not None:
            pairs.append((start, marker.end()))
            start = None
        else:
            last_unpaired_end = marker.start()

    kept = [bom]
    copied_until = 0
    for start, end in pairs:
        # Keep ambiguous regions intact so a later run cannot pair previously unmatched markers.
        if first_unpaired_start is not None and first_unpaired_start < start < last_unpaired_end:
            continue
        kept.append(body[copied_until:start])
        copied_until = end
        if start == 0:
            # Remove the blank separator that sync inserts after its prepended hook.
            if body.startswith("\r\n", copied_until):
                copied_until += 2
            elif body.startswith("\n", copied_until):
                copied_until += 1
    kept.append(body[copied_until:])
    return "".join(kept)

def sync_hooks(memory_root: Path, targets: list[Path], create_dirs: bool) -> None:
    targets = config_targets(memory_root, targets)
    init_memory(memory_root)
    for name in ("README.md", "MEMORY_PROTOCOL.md"):
        atomic_write(memory_root / name, read_template(name) + "\n", memory_root=memory_root)
    hook_block = read_template("hook-block.md")
    for file_path in targets:
        if not file_path.parent.exists():
            if create_dirs:
                file_path.parent.mkdir(parents=True, exist_ok=True)
            else:
                continue
        existing = read_config(file_path) if file_path.exists() else ""
        cleaned = strip_hook(existing)
        bom = UTF8_BOM if cleaned.startswith(UTF8_BOM) else ""
        user_text = cleaned[len(bom):]
        updated = f"{bom}{hook_block}\n" + (f"\n{user_text}" if user_text else "")
        if updated != existing:
            atomic_write(file_path, updated)
        print(f"Synced hook: {file_path}")

def uninstall_hooks(memory_root: Path, targets: list[Path], purge: bool) -> None:
    if purge:
        validate_store_path(memory_root, memory_root, directory=True)
    targets = config_targets(memory_root, targets)
    for file_path in targets:
        if not file_path.exists():
            continue
        existing = read_config(file_path)
        cleaned = strip_hook(existing)
        if cleaned != existing:
            atomic_write(file_path, cleaned)
            print(f"Removed hook from: {file_path}")
    if purge and memory_root.exists():
        shutil.rmtree(memory_root)
        print(f"Deleted memory store: {memory_root}")

def show_status(memory_root: Path, targets: list[Path]) -> None:
    print(f"Memory store exists: {memory_root.exists()} ({memory_root})")
    for file_path in targets:
        if not file_path.exists():
            continue
        content = read_config(file_path)
        has_hook = strip_hook(content) != content
        print(f"[{'HOOKED' if has_hook else 'PLAIN '}] {file_path}")

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-memory")
    parser.add_argument("command", nargs="?", default="help", choices=["init", "sync", "status", "uninstall", "help"])
    parser.add_argument("--path", action="append", default=[], dest="extra_paths")
    parser.add_argument("--create-dirs", action="store_true")
    parser.add_argument("--purge", action="store_true")
    return parser

def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    home = Path.home()
    memory_root = home / ".agent-memory"
    extra = [expand_user_path(p, home) for p in args.extra_paths]
    targets = list(dict.fromkeys([*default_targets(home), *extra]))
    try:
        if args.command == "init":
            init_memory(memory_root)
        elif args.command == "sync":
            sync_hooks(memory_root, targets, args.create_dirs)
        elif args.command == "status":
            show_status(memory_root, targets)
        elif args.command == "uninstall":
            uninstall_hooks(memory_root, targets, args.purge)
        else:
            build_parser().print_help()
    except (OSError, RuntimeError) as error:
        print(f"agent-memory: {error}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
