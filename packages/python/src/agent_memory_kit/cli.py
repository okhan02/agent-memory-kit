from __future__ import annotations

import argparse
import re
import shutil
import sys
from importlib import resources
from pathlib import Path

START_MARKER = "<!-- AGENT-MEMORY:START -->"
END_MARKER = "<!-- AGENT-MEMORY:END -->"
HOOK_PATTERN = re.compile(rf"\s*{re.escape(START_MARKER)}.*?{re.escape(END_MARKER)}\s*", re.DOTALL)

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
    return Path(raw).resolve()

def write_if_missing(target: Path, content: str) -> None:
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content + "\n", encoding="utf-8")
        print(f"Created: {target}")
    else:
        print(f"Preserved existing: {target}")

def init_memory(memory_root: Path) -> None:
    (memory_root / "_global" / "cases").mkdir(parents=True, exist_ok=True)
    write_if_missing(memory_root / "README.md", read_template("README.md"))
    write_if_missing(memory_root / "MEMORY_PROTOCOL.md", read_template("MEMORY_PROTOCOL.md"))
    write_if_missing(memory_root / "_global" / "index.md", "# Global Error Index\n# Format: ID | Tool/Code | Keywords | Short Symptom")

def sync_hooks(memory_root: Path, targets: list[Path], create_dirs: bool) -> None:
    init_memory(memory_root)
    (memory_root / "README.md").write_text(read_template("README.md") + "\n", encoding="utf-8")
    (memory_root / "MEMORY_PROTOCOL.md").write_text(read_template("MEMORY_PROTOCOL.md") + "\n", encoding="utf-8")
    hook_block = read_template("hook-block.md")
    for file_path in targets:
        if not file_path.parent.exists():
            if create_dirs:
                file_path.parent.mkdir(parents=True, exist_ok=True)
            else:
                continue
        existing = file_path.read_text(encoding="utf-8") if file_path.exists() else ""
        cleaned = HOOK_PATTERN.sub("\n\n", existing).strip()
        file_path.write_text(f"{hook_block}\n\n{cleaned}\n" if cleaned else f"{hook_block}\n", encoding="utf-8")
        print(f"Synced hook: {file_path}")

def uninstall_hooks(memory_root: Path, targets: list[Path], purge: bool) -> None:
    for file_path in targets:
        if not file_path.exists():
            continue
        existing = file_path.read_text(encoding="utf-8")
        cleaned = HOOK_PATTERN.sub("\n\n", existing).strip()
        if cleaned != existing.strip():
            file_path.write_text(f"{cleaned}\n" if cleaned else "", encoding="utf-8")
            print(f"Removed hook from: {file_path}")
    if purge and memory_root.exists():
        shutil.rmtree(memory_root)
        print(f"Deleted memory store: {memory_root}")

def show_status(memory_root: Path, targets: list[Path]) -> None:
    print(f"Memory store exists: {memory_root.exists()} ({memory_root})")
    for file_path in targets:
        if not file_path.exists():
            continue
        content = file_path.read_text(encoding="utf-8")
        has_hook = START_MARKER in content and END_MARKER in content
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
    return 0

if __name__ == "__main__":
    sys.exit(main())
