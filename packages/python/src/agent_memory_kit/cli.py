from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from tempfile import NamedTemporaryFile

START_MARKER = "<!-- AGENT-MEMORY:START -->"
END_MARKER = "<!-- AGENT-MEMORY:END -->"
MARKER_PATTERN = re.compile(rf"^({re.escape(START_MARKER)}|{re.escape(END_MARKER)})(?:\r?\n|$)", re.MULTILINE)
UTF8_BOM = "\ufeff"
SCOPE_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
RESERVED_SCOPE = re.compile(r"con|prn|aux|nul|com[1-9]|lpt[1-9]")
CASE_ID = r"(?:E-[0-9a-f]{4}|E[0-9]{3})"
ID_PATTERN = re.compile(CASE_ID, re.IGNORECASE | re.ASCII)
CASE_FILE_PATTERN = re.compile(rf"({CASE_ID})(-.+)(\.md)", re.IGNORECASE | re.ASCII)
GLOBAL_INDEX = "# Global Error Index\n# Format: ID | Tool/Code | Keywords | Short Symptom\n"


@dataclass(frozen=True)
class IndexRow:
    line: int
    fields: list[str]

    @property
    def case_id(self) -> str:
        return normalize_id(self.fields[0])


@dataclass(frozen=True)
class CaseFile:
    path: Path
    display_id: str | None

    @property
    def case_id(self) -> str | None:
        return normalize_id(self.display_id) if self.display_id is not None else None


@dataclass(frozen=True)
class Scope:
    index_path: Path
    index: str | None
    rows: list[IndexRow]
    cases: list[CaseFile]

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
        raw = str(home) + os.sep + raw[2:]
    return Path(os.path.abspath(raw))

def validate_store_path(memory_root: Path, target: Path, *, directory: bool = False) -> os.stat_result | None:
    if not target.is_relative_to(memory_root) or ".." in target.relative_to(memory_root).parts:
        raise ValueError(f"Path is outside the memory store: {target}")
    for candidate in (*reversed(target.parents), target):
        if not candidate.is_relative_to(memory_root):
            continue
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            return None
        if is_link(info):
            raise OSError(f"Refusing symlink or junction in the memory store: {candidate}")
        expected_type = stat.S_ISDIR if directory or candidate != target else stat.S_ISREG
        if not expected_type(info.st_mode):
            kind = "directory in the memory store" if directory or candidate != target else "regular file"
            raise OSError(f"Expected a {kind}: {candidate}")
        if candidate == target:
            return info
    raise ValueError(f"Path is outside the memory store: {target}")

def is_link(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))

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
        memory_root / "_global" / "index.md": GLOBAL_INDEX,
    }
    validate_store_path(memory_root, cases, directory=True)
    for target in store_files:
        validate_store_path(memory_root, target)
    cases.mkdir(parents=True, exist_ok=True)
    for target, content in store_files.items():
        write_if_missing(memory_root, target, content)

def reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def registry_paths(memory_root: Path) -> list[Path]:
    try:
        content = read_store_file(memory_root, memory_root / "config.json")
    except OSError as error:
        raise OSError(f"Cannot safely read config.json: {error}") from error
    if content is None:
        return []
    try:
        config = json.loads(content, parse_constant=reject_json_constant)
    except (ValueError, RecursionError) as error:
        raise OSError("Invalid JSON in config.json.") from error
    if (
        not isinstance(config, dict) or config.keys() != {"extraPaths"}
        or not isinstance(config["extraPaths"], list)
        or any(not isinstance(value, str) or not value.strip() or re.search(r"[\x00\ud800-\udfff]", value)
               for value in config["extraPaths"])
    ):
        raise OSError("Invalid config.json schema: expected an object with an extraPaths array of non-empty path strings.")
    return [expand_user_path(value, memory_root.parent) for value in config["extraPaths"]]


def resolves_inside_store(resolved_store: Path, store_info: os.stat_result | None, candidate: Path) -> bool:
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


def resolved_hook_targets(
    memory_root: Path, targets: list[Path], report=None, *, for_mutation: bool = False,
) -> dict[Path, Path]:
    resolved_store = memory_root.resolve()
    try:
        store_info = resolved_store.stat()
    except FileNotFoundError:
        store_info = None

    try:
        registered = dict.fromkeys(registry_paths(memory_root))
    except OSError as error:
        if report is None:
            raise
        report(str(error), "config_error")
        registered = {}

    resolved_targets = {}
    for file_path in dict.fromkeys([*targets, *registered]):
        try:
            absolute = Path(os.path.abspath(file_path))
            resolved = file_path.resolve()
            if (
                absolute.is_relative_to(memory_root)
                or resolves_inside_store(resolved_store, store_info, resolved)
                or resolves_inside_store(resolved_store, store_info, file_path.parent.resolve())
            ):
                origin = " from config.json" if file_path in registered else ""
                raise OSError(f"Refusing hook target inside the memory store{origin}: {file_path}")
        except (OSError, RuntimeError) as error:
            if report is None:
                raise
            report(str(error), "config_error" if file_path in registered else "hook_error")
            continue
        # Preserve the legacy mutation messages when only built-in and CLI paths are used.
        display_path = resolved if for_mutation and not registered else file_path
        resolved_targets.setdefault(resolved, display_path)
    return resolved_targets

def read_config(file_path: Path) -> str:
    with file_path.open(encoding="utf-8", newline="") as stream:
        return stream.read()

def valid_scope(scope: str) -> bool:
    return scope == "_global" or bool(SCOPE_PATTERN.fullmatch(scope) and not RESERVED_SCOPE.fullmatch(scope))

def normalize_id(case_id: str) -> str:
    return case_id[:2].upper() + case_id[2:].lower()

def read_store_file(memory_root: Path, path: Path) -> str | None:
    if validate_store_path(memory_root, path) is None:
        return None
    try:
        return read_config(path)
    except UnicodeDecodeError as error:
        raise OSError(f"Invalid UTF-8 in memory store: {path}") from error

def scope_names(memory_root: Path, selected_scope: str | None = None, report=None) -> list[str]:
    if validate_store_path(memory_root, memory_root, directory=True) is None:
        return []
    if selected_scope is not None:
        if validate_store_path(memory_root, memory_root / selected_scope, directory=True) is not None:
            return [selected_scope]
        return []

    names = []
    for child in memory_root.iterdir():
        if not valid_scope(child.name):
            continue
        try:
            info = child.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(info.st_mode) or is_link(info):
            names.append(child.name)
    scopes = []
    for name in sorted(names, key=lambda name: (name != "_global", name)):
        try:
            if validate_store_path(memory_root, memory_root / name, directory=True) is not None:
                scopes.append(name)
        except OSError as error:
            if report is None:
                raise
            report(str(error))
    return scopes

def parse_index(content: str | None) -> list[IndexRow]:
    if content is None:
        return []
    rows = []
    for line, raw in enumerate(content.removeprefix(UTF8_BOM).split("\n")):
        fields = [field.strip() for field in raw.split("|")]
        if len(fields) in (3, 4) and ID_PATTERN.fullmatch(fields[0]):
            rows.append(IndexRow(line, fields))
    return rows

def list_case_files(memory_root: Path, directory: Path, report=None) -> list[CaseFile]:
    if validate_store_path(memory_root, directory, directory=True) is None:
        return []
    cases = []
    for path in sorted(directory.iterdir(), key=lambda item: os.fsencode(item.name)):
        if not path.name.endswith(".md"):
            continue
        try:
            if validate_store_path(memory_root, path) is None:
                continue
        except OSError as error:
            if report is None:
                raise
            report(str(error))
            continue
        match = CASE_FILE_PATTERN.fullmatch(path.name)
        cases.append(CaseFile(path, match[1] if match else None))
    return cases

def read_scope(memory_root: Path, name: str) -> Scope:
    project = memory_root / name
    index_path = project / "index.md"
    index = read_store_file(memory_root, index_path)
    return Scope(index_path, index, parse_index(index), list_case_files(memory_root, project / "cases"))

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
    resolved_targets = resolved_hook_targets(memory_root, targets, for_mutation=True)
    init_memory(memory_root)
    for name in ("README.md", "MEMORY_PROTOCOL.md"):
        atomic_write(memory_root / name, read_template(name) + "\n", memory_root=memory_root)
    hook_block = read_template("hook-block.md")
    for file_path, original in resolved_targets.items():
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
        print(f"Synced hook: {original}")

def uninstall_hooks(memory_root: Path, targets: list[Path], purge: bool) -> None:
    if purge:
        validate_store_path(memory_root, memory_root, directory=True)
    resolved_targets = resolved_hook_targets(memory_root, targets, for_mutation=True)
    for file_path, original in resolved_targets.items():
        if not file_path.exists():
            continue
        existing = read_config(file_path)
        cleaned = strip_hook(existing)
        if cleaned != existing:
            atomic_write(file_path, cleaned)
            print(f"Removed hook from: {original}")
    if purge and memory_root.exists():
        shutil.rmtree(memory_root)
        print(f"Deleted memory store: {memory_root}")

def gather_status(memory_root: Path, targets: list[Path]) -> dict:
    store_exists = validate_store_path(memory_root, memory_root, directory=True) is not None
    scopes = [
        {"scope": name, "caseCount": len(list_case_files(memory_root, memory_root / name / "cases"))}
        for name in scope_names(memory_root)
    ]
    hooks = [
        {"path": str(path), "status": "hooked" if strip_hook(content) != content else "plain"}
        for path, content in read_hooks(memory_root, targets)
    ]
    return {"storeExists": store_exists, "storePath": str(memory_root), "scopes": scopes, "targets": hooks}


def print_status(result: dict) -> None:
    exists = result["storeExists"]
    print(f"Memory store exists: {str(exists).lower()} ({result['storePath']})")
    if exists:
        print("Scopes:")
        for scope in result["scopes"]:
            print(f"  {scope['scope']}: {scope['caseCount']} case(s)")
    for target in result["targets"]:
        tag = "HOOKED" if target["status"] == "hooked" else "PLAIN "
        print(f"[{tag}] {target['path']}")


def read_hooks(memory_root: Path, targets: list[Path], report=None):
    for resolved, original in resolved_hook_targets(memory_root, targets, report).items():
        try:
            try:
                info = resolved.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode):
                raise OSError(f"Expected a regular hook file: {original}")
            try:
                content = read_config(resolved)
            except UnicodeDecodeError as error:
                raise OSError(f"Invalid UTF-8 in hook file: {resolved}") from error
        except OSError as error:
            if report is None:
                raise
            report(str(error))
            continue
        yield original, content

def gather_list(memory_root: Path, selected_scope: str | None) -> dict:
    exists = validate_store_path(memory_root, memory_root, directory=True) is not None
    scopes = []
    for name in scope_names(memory_root, selected_scope):
        scope = read_scope(memory_root, name)
        lines = split_lines((scope.index or "").removeprefix(UTF8_BOM))
        entries = []
        for row in scope.rows:
            case_id, *rest = row.fields
            tool, keywords, symptom = rest if len(rest) == 3 else [None, *rest]
            entries.append({
                "id": case_id, "tool": tool, "keywords": keywords, "symptom": symptom,
                "raw": strip_ending(lines[row.line]),
            })
        scopes.append({"scope": name, "entries": entries})
    return {"storeExists": exists, "scopeFilter": selected_scope, "scopes": scopes}


def print_list(result: dict) -> None:
    if not result["scopes"]:
        print("No scopes found.")
    for scope in result["scopes"]:
        print(f"{scope['scope']}:")
        if not scope["entries"]:
            print("  No indexed cases.")
        for entry in scope["entries"]:
            fields = [entry[key] for key in ("id", "tool", "keywords", "symptom") if entry[key] is not None]
            print("  " + " | ".join(fields))


def gather_search(memory_root: Path, selected_scope: str | None, query: str) -> dict:
    needle = query.lower()
    matches = []
    for name in scope_names(memory_root, selected_scope):
        scope = read_scope(memory_root, name)
        index_lines = (scope.index or "").removeprefix(UTF8_BOM).split("\n")
        matching_cases = []
        for case in scope.cases:
            body = read_store_file(memory_root, case.path)
            if body is not None and needle in body.lower():
                matching_cases.append(case)
        matched_ids = {case.case_id for case in matching_cases}
        returned_ids = set()
        for row in scope.rows:
            if row.case_id in matched_ids or needle in index_lines[row.line].lower():
                matches.append({
                    "scope": name, "id": row.fields[0], "source": "index", "file": None,
                    "summary": " | ".join(row.fields),
                })
                returned_ids.add(row.case_id)
        for case in matching_cases:
            if case.case_id not in returned_ids:
                matches.append({
                    "scope": name, "id": case.display_id, "source": "case", "file": case.path.name,
                    "summary": f"Case file: {case.path.name}",
                })
    return {"query": query, "scopeFilter": selected_scope, "matches": matches}


def print_search(result: dict) -> None:
    for match in result["matches"]:
        fields = [match["scope"]]
        if match["source"] == "case":
            fields.append(match["id"] or match["file"])
        print(" | ".join([*fields, match["summary"]]))
    if not result["matches"]:
        print("No matches found")


SECRET_PATTERNS = (
    ("credential", re.compile(r"[a-z][a-z0-9+.-]*://[^\s:/@<>]+:[^\s/@<>]+@[^\s/@<>]+", re.IGNORECASE | re.ASCII)),
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("token", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|AKIA[A-Z0-9]{16})\b", re.ASCII)),
    ("home path", re.compile(r"(?:\b[a-z]:[\\/]Users[\\/]|/(?:Users|home)/)[^\s/\\<>]+", re.IGNORECASE | re.ASCII)),
)
MARKER_LIKE = re.compile(r"<!--\s*AGENT-MEMORY\s*:\s*(?:START|END)\b", re.IGNORECASE | re.ASCII)

def suspicious_lines(content: str, relative_path: str, report) -> None:
    for number, line in enumerate(content.split("\n"), start=1):
        for kind, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                report(f"Potential unredacted {kind} in {relative_path}:{number}", "redaction")

def malformed_hooks(content: str) -> bool:
    inside = False
    for line in split_lines(content.removeprefix(UTF8_BOM)):
        marker = strip_ending(line)
        if not MARKER_LIKE.search(marker):
            continue
        if marker == START_MARKER and not inside:
            inside = True
        elif marker == END_MARKER and inside:
            inside = False
        else:
            return True
    return inside

def doctor_scope(memory_root: Path, name: str, report) -> None:
    directory = memory_root / name
    cases = []
    index = None
    index_path = directory / "index.md"
    try:
        index = read_store_file(memory_root, index_path)
    except OSError as error:
        report(str(error))
    try:
        cases = list_case_files(memory_root, directory / "cases", report)
    except OSError as error:
        report(str(error))

    indexed = set()
    case_ids = {case.case_id for case in cases}
    duplicate_rows = set()
    for row in parse_index(index):
        if row.case_id in indexed and row.case_id not in duplicate_rows:
            report(f"Duplicate index ID {row.case_id} in {name}", "duplicate_index_id")
            duplicate_rows.add(row.case_id)
        if row.case_id not in indexed and row.case_id not in case_ids:
            report(f"Missing case file for {row.case_id} in {name}", "missing_case")
        indexed.add(row.case_id)
    if index is not None:
        suspicious_lines(index.removeprefix(UTF8_BOM), f"{name}/index.md", report)

    seen_cases = set()
    duplicate_cases = set()
    for case in cases:
        relative = f"{name}/cases/{case.path.name}"
        if case.case_id is not None:
            if case.case_id in seen_cases and case.case_id not in duplicate_cases:
                report(f"Duplicate case ID {case.case_id} in {name}", "duplicate_case_id")
                duplicate_cases.add(case.case_id)
            seen_cases.add(case.case_id)
        if case.case_id not in indexed:
            report(f"Orphan case file {relative}", "orphan_case")
        try:
            content = read_store_file(memory_root, case.path)
        except OSError as error:
            report(str(error))
            continue
        if content is not None:
            lines = len(split_lines(content))
            if lines > 20:
                report(f"{relative} exceeds 20 lines ({lines})", "case_too_long")
            suspicious_lines(content, relative, report)

def gather_doctor(memory_root: Path, targets: list[Path]) -> dict:
    distinct = {}

    def report(message: str, issue_type: str = "store_error") -> None:
        distinct.setdefault(message, {"type": issue_type, "message": message})

    try:
        validate_store_path(memory_root, memory_root, directory=True)
    except OSError as error:
        report(str(error))
    else:
        for relative, directory in (("README.md", False), ("MEMORY_PROTOCOL.md", False),
                                    ("_global/index.md", False), ("_global/cases", True)):
            try:
                if validate_store_path(memory_root, memory_root / relative, directory=directory) is None:
                    report(f"Missing {relative}", "missing_store_entry")
            except OSError as error:
                report(str(error))
        try:
            global_path = memory_root / "_global"
            if validate_store_path(memory_root, global_path, directory=True) and os.path.lexists(global_path / ".promote.lock"):
                report("Promotion lock exists in _global", "promotion_lock")
        except OSError as error:
            report(str(error))
        try:
            for name in scope_names(memory_root, report=report):
                doctor_scope(memory_root, name, report)
        except OSError as error:
            report(str(error))
        try:
            for target, content in read_hooks(memory_root, targets, report):
                if malformed_hooks(content):
                    report(f"Malformed hook markers in {target}", "malformed_hook")
        except (OSError, RuntimeError) as error:
            report(str(error))
    issues = list(distinct.values())
    return {"storePath": str(memory_root), "ok": not issues, "issueCount": len(issues), "issues": issues}


def print_doctor(result: dict) -> None:
    for issue in result["issues"]:
        print(f"Issue: {issue['message']}")
    print("No issues found." if result["ok"] else f"Doctor found {result['issueCount']} issue(s).")


def line_ending(content: str) -> str:
    match = re.search(r"\r?\n", content)
    return match[0] if match else "\n"

def split_lines(content: str) -> list[str]:
    return re.findall(r"[^\n]*\n|[^\n]+$", content)

def strip_ending(line: str) -> str:
    return line[:-2] if line.endswith("\r\n") else line.removesuffix("\n")

def promoted_case(content: str, scope: str, case_id: str, destination_id: str, slug: str) -> str:
    bom = UTF8_BOM if content.startswith(UTF8_BOM) else ""
    body = content[len(bom):]
    line_end = line_ending(body)
    lines = split_lines(body)
    heading_pattern = re.compile(rf"^(#[ \t]+){re.escape(case_id)}(?=[ \t]*:)", re.IGNORECASE | re.ASCII)
    heading = next((index for index, line in enumerate(lines) if heading_pattern.match(line)), -1)
    if case_id != destination_id:
        if heading >= 0:
            lines[heading] = heading_pattern.sub(lambda match: match[1] + destination_id, lines[heading], count=1)
        else:
            lines.insert(0, f"# {destination_id}: {slug}{line_end}")
    scope_pattern = re.compile(rf"^(- Scope:[ \t]*){re.escape(scope)}([ \t]*)(\r?\n)?\Z")
    updated = False
    for index, line in enumerate(lines):
        lines[index], count = scope_pattern.subn(lambda match: f"{match[1]}_global{match[2]}{match[3] or ''}", line)
        if count:
            updated = True
    if not updated:
        position = max(0, heading) + bool(lines)
        if position and not lines[position - 1].endswith("\n"):
            lines[position - 1] += line_end
        lines.insert(position, f"- Scope: _global{line_end}")
    return bom + "".join(lines)

@dataclass(frozen=True)
class Promotion:
    source_index: Path
    previous_source_index: str
    next_source_index: str
    source_case: Path
    previous_case: str
    global_index: Path
    previous_global_index: str
    next_global_index: str
    destination_case: Path
    next_case: str
    destination_id: str

def prepare_promotion(memory_root: Path, project: str, case_id: str) -> tuple[Scope, IndexRow, CaseFile, str, Scope]:
    source = read_scope(memory_root, project)
    rows = [row for row in source.rows if row.case_id == case_id]
    cases = [case for case in source.cases if case.case_id == case_id]
    if len(rows) > 1 or len(cases) > 1:
        raise OSError(f"Ambiguous source {project}/{case_id}. Run agent-memory doctor to resolve the ambiguity.")
    if not rows or not cases or source.index is None:
        raise OSError(f"Case {project}/{case_id} must have an index row and case file. Run agent-memory doctor.")
    case = cases[0]
    content = read_store_file(memory_root, case.path)
    if content is None:
        raise OSError(f"Case {project}/{case_id} must have an index row and case file. Run agent-memory doctor.")

    global_scope = read_scope(memory_root, "_global")
    global_cases = memory_root / "_global" / "cases"
    if global_scope.index is None or validate_store_path(memory_root, global_cases, directory=True) is None:
        raise OSError("Global index and cases directory are required. Run agent-memory doctor.")
    return source, rows[0], case, content, global_scope

def free_case_id(occupied: set, start: int, scope: str) -> str:
    for offset in range(0x10000):
        candidate = f"E-{(start + offset) % 0x10000:04x}"
        if candidate not in occupied:
            return candidate
    raise OSError(f"No free case ID in {scope}.")


def plan_promotion(project: str, case_id: str, source: Scope, row: IndexRow, case: CaseFile,
                   content: str, global_scope: Scope) -> Promotion:
    assert source.index is not None and global_scope.index is not None
    occupied = {row.case_id for row in global_scope.rows} | {item.case_id for item in global_scope.cases}
    destination_id = case_id
    if case_id in occupied:
        destination_id = free_case_id(occupied, secrets.randbelow(0x10000), "_global")

    source_bom = UTF8_BOM if source.index.startswith(UTF8_BOM) else ""
    source_lines = split_lines(source.index[len(source_bom):])
    raw_row = strip_ending(source_lines.pop(row.line))
    suffix = case.path.name[len(case_id):]
    filename = case.path.name
    if destination_id != case_id:
        filename = destination_id + suffix
        raw_row = re.sub(rf"^(\s*){case_id}", lambda match: match[1] + destination_id, raw_row,
                         count=1, flags=re.IGNORECASE | re.ASCII)
    next_case = promoted_case(content, project, case_id, destination_id, suffix[1:-3])
    global_index = global_scope.index
    ending = line_ending(global_index)
    separator = ending if global_index.removeprefix(UTF8_BOM) and not global_index.endswith("\n") else ""
    return Promotion(source.index_path, source.index, source_bom + "".join(source_lines), case.path,
                     content, global_scope.index_path, global_index, global_index + separator + raw_row + ending,
                     global_scope.index_path.parent / "cases" / filename, next_case, destination_id)

def check_store_snapshot(memory_root: Path, path: Path, expected: str | None) -> None:
    if read_store_file(memory_root, path) != expected:
        raise OSError("Store changed during promotion. Run agent-memory doctor before retrying.")

def apply_promotion(memory_root: Path, plan: Promotion) -> None:
    wrote_case = wrote_global = removed_source = False
    step = "writing the global case file"
    try:
        check_store_snapshot(memory_root, plan.source_index, plan.previous_source_index)
        check_store_snapshot(memory_root, plan.source_case, plan.previous_case)
        wrote_case = atomic_write(plan.destination_case, plan.next_case, memory_root=memory_root, create_only=True)
        if not wrote_case:
            raise OSError("Store changed during promotion. Run agent-memory doctor before retrying.")
        step = "updating the global index"
        check_store_snapshot(memory_root, plan.global_index, plan.previous_global_index)
        atomic_write(plan.global_index, plan.next_global_index, memory_root=memory_root)
        wrote_global = True
        step = "removing the source case file"
        check_store_snapshot(memory_root, plan.source_index, plan.previous_source_index)
        check_store_snapshot(memory_root, plan.source_case, plan.previous_case)
        plan.source_case.unlink()
        removed_source = True
        step = "updating the source index"
        check_store_snapshot(memory_root, plan.source_index, plan.previous_source_index)
        atomic_write(plan.source_index, plan.next_source_index, memory_root=memory_root)
    except OSError as error:
        recovery = ""
        try:
            if removed_source and not atomic_write(plan.source_case, plan.previous_case, memory_root=memory_root, create_only=True):
                check_store_snapshot(memory_root, plan.source_case, plan.previous_case)
            if wrote_global:
                check_store_snapshot(memory_root, plan.global_index, plan.next_global_index)
                atomic_write(plan.global_index, plan.previous_global_index, memory_root=memory_root)
            if wrote_case:
                check_store_snapshot(memory_root, plan.destination_case, plan.next_case)
                plan.destination_case.unlink()
        except OSError:
            recovery = " Recovery incomplete. Run agent-memory doctor."
        raise OSError(f"Promotion failed while {step}: {error}{recovery}") from error

@contextmanager
def store_lock(memory_root: Path):
    lock = memory_root / "_global" / ".promote.lock"
    validate_store_path(memory_root, lock.parent, directory=True)
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise OSError("Promotion lock exists. Run agent-memory doctor before retrying.") from error
    owner = lock.lstat()
    try:
        yield
    finally:
        current = validate_store_path(memory_root, lock, directory=True)
        if current is not None and os.path.samestat(owner, current):
            lock.rmdir()


def promote(memory_root: Path, project: str, case_id: str) -> None:
    case_id = normalize_id(case_id)
    prepare_promotion(memory_root, project, case_id)
    with store_lock(memory_root):
        plan = plan_promotion(project, case_id, *prepare_promotion(memory_root, project, case_id))
        apply_promotion(memory_root, plan)
    if plan.destination_id != case_id:
        print(f"Remapped ID {case_id} to {plan.destination_id}.")
    print(f"Promoted {project}/{case_id} to _global/{plan.destination_id}.")

def require_store(root: Path) -> None:
    if validate_store_path(root, root, directory=True) is None:
        raise OSError("Memory store missing. Run agent-memory init.")


def check_backup_tree(root: Path) -> None:
    require_store(root)
    pending = [root]
    while pending:
        for target in pending.pop().iterdir():
            info = target.lstat()
            if is_link(info):
                raise OSError(f"Refusing symlink or junction in memory store: {target}")
            if stat.S_ISDIR(info.st_mode):
                pending.append(target)
            elif not stat.S_ISREG(info.st_mode):
                raise OSError("Unsafe entry in memory store.")


def backup(root: Path, init: bool, message: str | None, no_commit: bool) -> None:
    check_backup_tree(root)
    # Pin Git to this store even inside another repository or a Git hook.
    env = os.environ.copy()
    for key in ("GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                "GIT_PREFIX", "GIT_QUARANTINE_PATH"):
        env.pop(key, None)
    env.update(GIT_DIR=str(root / ".git"), GIT_WORK_TREE=str(root))

    def git(*args: str) -> int:
        try:
            result = subprocess.run(["git", *args], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            raise OSError("Git unavailable. Install git and check PATH.") from error
        if result.returncode == 0 or (args[0] == "diff" and result.returncode == 1):
            return result.returncode
        hint = " Check Git author identity and commit settings." if args[0] == "commit" else ""
        raise OSError(f"Git {args[0]} failed.{hint}")

    git("--version")
    if validate_store_path(root, root / ".git", directory=True) is None:
        if not init:
            raise OSError("No backup repository. Pass --init to initialize Git in the memory store.")
        git("init")
    if init:
        atomic_write(root / ".gitignore", "*.lock\n.promote.lock/\n*.tmp\n*.tmp.*\n", memory_root=root, create_only=True)
    git("add", "-A")
    if not git("diff", "--cached", "--quiet"):
        print("Nothing to back up.")
    elif no_commit:
        print("Backup staged.")
    else:
        git("commit", "-m", message or "backup: agent-memory snapshot")
        print("Backup committed.")


PLAYBOOK_FORMAT = "agent-memory-playbook"
INVALID_BUNDLE = "Invalid or unsafe playbook. Check format, scopes, case IDs, filenames and content (1 MiB maximum per case)."


def playbook_path(root: Path, raw: str, *, output: bool = False) -> Path:
    path = expand_user_path(raw, root.parent)
    unsafe = OSError("Unsafe or inaccessible playbook path.")
    if path.is_relative_to(root) or path.parent == path:
        raise unsafe
    try:
        # Resolve ancestors first and keep the leaf intact for the no-follow check.
        parent = path.parent.resolve(strict=True)
        if not stat.S_ISDIR(parent.lstat().st_mode):
            raise unsafe
        target = parent / path.name
        resolved_root = root.resolve()
        try:
            root_info = resolved_root.stat()
        except FileNotFoundError:
            root_info = None
        if resolves_inside_store(resolved_root, root_info, parent):
            raise unsafe
        try:
            info = target.lstat()
        except FileNotFoundError:
            if output:
                return target
            raise unsafe
        if is_link(info) or not stat.S_ISREG(info.st_mode):
            raise unsafe
        return target
    except (OSError, RuntimeError, ValueError):
        raise unsafe from None


def validate_playbook(bundle: dict, remap_scope: str | None = None) -> None:
    invalid = OSError(INVALID_BUNDLE)
    if (not isinstance(bundle, dict) or bundle.keys() != {"format", "version", "exportedAt", "scopes"}
            or bundle["format"] != PLAYBOOK_FORMAT or isinstance(bundle["version"], bool) or bundle["version"] != 1
            or not isinstance(bundle["scopes"], list) or not isinstance(bundle["exportedAt"], str)
            or not re.fullmatch(r"[0-9]{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)", bundle["exportedAt"])):
        raise invalid
    try:
        datetime.fromisoformat(bundle["exportedAt"].replace("Z", "+00:00"))
    except ValueError:
        raise invalid from None
    scopes = set()
    for group in bundle["scopes"]:
        if (not isinstance(group, dict) or group.keys() != {"scope", "cases"}
                or not isinstance(group["scope"], str) or not valid_scope(group["scope"])
                or group["scope"] in scopes or not isinstance(group["cases"], list)):
            raise invalid
        scopes.add(group["scope"])
        ids = set()
        for item in group["cases"]:
            if (not isinstance(item, dict) or item.keys() != {"id", "filename", "indexRow", "content"}
                    or any(not isinstance(value, str) or re.search(r"[\0\ud800-\udfff]", value) for value in item.values())):
                raise invalid
            case_id, filename = item["id"], item["filename"]
            row, content = item["indexRow"], item["content"]
            key = normalize_id(case_id)
            match = CASE_FILE_PATTERN.fullmatch(filename)
            rows = parse_index(row)
            if (not ID_PATTERN.fullmatch(case_id) or key in ids or not filename.endswith(".md") or ".." in filename or ".tmp." in filename
                    or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename) or len(filename.encode()) > 255
                    or not match or normalize_id(match[1]) != key or re.search(r"[\r\n\ufeff]", row)
                    or not rows or rows[0].case_id != key or not content.strip() or len(content.encode()) > 1024 * 1024):
                raise invalid
            ids.add(key)
            heading = re.search(rf"^#[ \t]+({CASE_ID})[ \t]*:", content.removeprefix(UTF8_BOM), re.I | re.M | re.ASCII)
            if heading and normalize_id(heading[1]) != key:
                raise invalid
            for declared in re.findall(r"^- Scope:[ \t]*([^\r\n]*)", content, re.M):
                declared = declared.strip()
                if not valid_scope(declared) or declared not in (group["scope"], remap_scope):
                    raise invalid


def export_playbook(root: Path, out: str, scope: str | None) -> None:
    require_store(root)
    names = scope_names(root, scope)
    if scope and not names:
        raise OSError("Requested scope does not exist.")
    scopes = []
    for name in names:
        source = read_scope(root, name)
        cases = [case for case in source.cases if ".tmp." not in case.path.name]
        files = {case.case_id: case for case in cases}
        lines = split_lines((source.index or "").removeprefix(UTF8_BOM))
        records = []
        for row in source.rows:
            case = files.pop(row.case_id, None)
            if case is None:
                raise OSError("Missing or ambiguous case. Run agent-memory doctor.")
            records.append({
                "id": row.fields[0], "filename": case.path.name, "indexRow": strip_ending(lines[row.line]),
                "content": read_store_file(root, case.path),
            })
        if files or len(records) != len(cases):
            raise OSError("Unindexed or ambiguous case. Run agent-memory doctor.")
        scopes.append({"scope": name, "cases": records})
    timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    bundle = {"format": PLAYBOOK_FORMAT, "version": 1, "exportedAt": timestamp, "scopes": scopes}
    validate_playbook(bundle)
    atomic_write(playbook_path(root, out, output=True), json.dumps(bundle, indent=2, ensure_ascii=False) + "\n")
    print(f"Exported {sum(len(group['cases']) for group in scopes)} case(s).")


def normalized_case(content: str) -> str:
    return content.removeprefix(UTF8_BOM).replace("\r\n", "\n")


def rewrite_case(item: dict, case_id: str, scope: str) -> tuple[str, str]:
    suffix = item["filename"][len(item["id"]):]
    content = re.sub(r"^(- Scope:[ \t]*)[^\r\n]*?([ \t]*)(?=\r?$)", lambda match: match[1] + scope + match[2],
                     item["content"], flags=re.M)
    if case_id == item["id"]:
        return item["filename"], content
    body = content.removeprefix(UTF8_BOM)
    bom = UTF8_BOM if content.startswith(UTF8_BOM) else ""
    heading = re.compile(rf"^(#[ \t]+){item['id']}(?=[ \t]*:)", re.I | re.M | re.ASCII)
    if heading.search(body):
        body = heading.sub(lambda match: match[1] + case_id, body, count=1)
    else:
        body = f"# {case_id}: {suffix[1:-3]}{line_ending(body)}{body}"
    return case_id + suffix, bom + body


@dataclass(frozen=True)
class ImportWrite:
    path: Path
    before: str | None
    after: str


def plan_import(root: Path, bundle: dict, scope: str | None) -> tuple[list[str], list[Path], list[ImportWrite]]:
    groups = {"_global": []}
    for group in bundle["scopes"]:
        groups.setdefault(scope or group["scope"], []).extend(group["cases"])
    actions = []
    directories = []
    writes = []
    for name in ("README.md", "MEMORY_PROTOCOL.md"):
        path = root / name
        if validate_store_path(root, path) is None:
            writes.append(ImportWrite(path, None, read_template(name) + "\n"))
    for name, items in groups.items():
        destination = read_scope(root, name)
        cases = root / name / "cases"
        directories.extend([cases.parent, cases])
        existing = {}
        occupied = {row.case_id for row in destination.rows}
        for case in destination.cases:
            if case.case_id is None:
                continue
            if case.case_id in existing:
                raise OSError("Ambiguous destination. Run agent-memory doctor.")
            existing[case.case_id] = (case.path.name, read_store_file(root, case.path))
            occupied.add(case.case_id)
        reserved = occupied | {normalize_id(item["id"]) for item in items}
        candidate = 0
        rows = []
        for item in items:
            case_id = item["id"]
            key = normalize_id(case_id)
            filename, content = rewrite_case(item, case_id, name)
            if key in existing and normalized_case(existing[key][1]) == normalized_case(content):
                actions.append(f"skip {name}/{case_id}")
                continue
            if key in occupied:
                # Probe in the same order in both runtimes, recognizing an earlier remap on retry.
                suffix = item["filename"][len(item["id"]):]
                if any(
                    previous != key and previous.startswith("E-") and old_name[6:] == suffix
                    and normalized_case(old_body) == normalized_case(rewrite_case(item, previous, name)[1])
                    for previous, (old_name, old_body) in existing.items()
                ):
                    actions.append(f"skip {name}/{item['id']}")
                    continue
                case_id = free_case_id(reserved, candidate, name)
                reserved.add(case_id)
                candidate = int(case_id[2:], 16) + 1
                filename, content = rewrite_case(item, case_id, name)
                actions.append(f"remap {name}/{item['id']} -> {case_id}")
            else:
                actions.append(f"add {name}/{case_id}")
            occupied.add(normalize_id(case_id))
            existing[normalize_id(case_id)] = (filename, content)
            writes.append(ImportWrite(cases / filename, None, content))
            row = item["indexRow"]
            if case_id != item["id"]:
                row = re.sub(item["id"], case_id, row, count=1, flags=re.I | re.ASCII)
            rows.append(row)
        if rows or destination.index is None:
            base = destination.index
            if base is None:
                base = GLOBAL_INDEX if name == "_global" else "# Error Index\n"
            ending = line_ending(base)
            separator = ending if rows and base.removeprefix(UTF8_BOM) and not base.endswith("\n") else ""
            after = base + separator + "".join(row + ending for row in rows)
            writes.append(ImportWrite(destination.index_path, destination.index, after))
    return actions, directories, writes


def apply_import(root: Path, bundle: dict, scope: str | None) -> list[str]:
    created = []

    def ensure_directory(directory: Path) -> None:
        if validate_store_path(root, directory, directory=True) is not None:
            return
        try:
            directory.mkdir()
            created.append(directory)
        except FileExistsError:
            if validate_store_path(root, directory, directory=True) is None:
                raise

    try:
        ensure_directory(root)
        ensure_directory(root / "_global")
        with store_lock(root):
            actions, directories, writes = plan_import(root, bundle, scope)
            applied = []
            try:
                for directory in directories:
                    ensure_directory(directory)
                for change in writes:
                    check_store_snapshot(root, change.path, change.before)
                    if not atomic_write(change.path, change.after, memory_root=root, create_only=change.before is None):
                        raise OSError("Store changed during import.")
                    applied.append(change)
            except OSError as error:
                incomplete = False
                for change in reversed(applied):
                    try:
                        check_store_snapshot(root, change.path, change.after)
                        if change.before is None:
                            change.path.unlink()
                        else:
                            atomic_write(change.path, change.before, memory_root=root)
                    except OSError:
                        incomplete = True
                recovery = " Recovery incomplete. Run agent-memory doctor." if incomplete else " Changes rolled back."
                raise OSError("Import failed." + recovery) from error
            return actions
    except OSError:
        for directory in reversed(created):
            try:
                if validate_store_path(root, directory, directory=True):
                    directory.rmdir()
            except OSError:
                # A concurrent writer may now own files here. Never remove a non-empty directory.
                pass
        raise


def import_playbook(root: Path, raw: str, scope: str | None, dry_run: bool) -> None:
    path = playbook_path(root, raw)
    try:
        bundle = json.loads(read_config(path), parse_constant=reject_json_constant)
    except (OSError, ValueError, RecursionError):
        raise OSError(INVALID_BUNDLE) from None
    validate_playbook(bundle, scope)
    if dry_run:
        actions, _, _ = plan_import(root, bundle, scope)
        for action in actions:
            print(action)
    else:
        actions = apply_import(root, bundle, scope)
    added, remapped, skipped = (sum(action.startswith(verb) for action in actions) for verb in ("add", "remap", "skip"))
    label = "Dry run" if dry_run else "Imported"
    print(f"{label}: added={added} remapped={remapped} skipped={skipped}")


USAGE = """Usage:
  agent-memory init
  agent-memory sync [--path <config-file>] [--create-dirs]
  agent-memory status [--path <config-file>] [--json]
  agent-memory list [--scope <scope>] [--json]
  agent-memory search <query> [--scope <scope>] [--json]
  agent-memory doctor [--path <config-file>] [--json]
  agent-memory backup [--init] [--message <msg>] [--no-commit]
  agent-memory export --out <file> [--scope <scope>]
  agent-memory import <file> [--scope <scope>] [--dry-run]
  agent-memory promote <project-slug> <ID>
  agent-memory uninstall [--path <config-file>] [--purge]
  agent-memory help | --help | -h

Optional hook targets: ~/.agent-memory/config.json (extraPaths array)."""

COMMANDS = {
    "init": (0, ()),
    "sync": (0, ("--path", "--create-dirs")),
    "status": (0, ("--path", "--json")),
    "list": (0, ("--scope", "--json")),
    "search": (1, ("--scope", "--json")),
    "doctor": (0, ("--path", "--json")),
    "backup": (0, ("--init", "--message", "--no-commit")),
    "export": (0, ("--out", "--scope")),
    "import": (1, ("--scope", "--dry-run")),
    "promote": (2, ()),
    "uninstall": (0, ("--path", "--purge")),
}

def parse_args(argv: list[str]) -> tuple[str, list[str], list[str], str | None, set[str], dict[str, str]]:
    command, *tokens = argv or ["help"]
    help_flags = ("help", "--help", "-h")
    if command in help_flags and not tokens:
        return "help", [], [], None, set(), {}
    if command not in COMMANDS:
        raise ValueError
    count, allowed = COMMANDS[command]
    positionals, paths, flags = [], [], set()
    scope = None
    values = {}
    options = True
    args = iter(tokens)
    for token in args:
        if options and token == "--":
            options = False
        elif options and token in ("--help", "-h"):
            return "help", [], [], None, set(), {}
        elif options and token.startswith("-"):
            flag, equals, value = token.partition("=")
            if flag not in allowed:
                raise ValueError
            if flag in ("--path", "--scope", "--out", "--message"):
                if not equals:
                    value = next(args, "")
                    if value.startswith("-"):
                        raise ValueError
                if not value:
                    raise ValueError
                if flag == "--path":
                    paths.append(value)
                elif flag in ("--out", "--message"):
                    if flag in values or not value.strip():
                        raise ValueError
                    values[flag] = value
                else:
                    if scope is not None or not valid_scope(value):
                        raise ValueError
                    scope = value
            elif equals:
                raise ValueError
            else:
                flags.add(flag)
        else:
            positionals.append(token)
    if len(positionals) != count or any(not value.strip() for value in positionals):
        raise ValueError
    if command == "export" and "--out" not in values:
        raise ValueError
    if command == "promote":
        project, case_id = positionals
        if project == "_global" or not valid_scope(project) or not ID_PATTERN.fullmatch(case_id):
            raise ValueError
    return command, positionals, paths, scope, flags, values

def print_result(flags: set[str], result: dict, render_text) -> None:
    if "--json" in flags:
        sys.stdout.buffer.write((json.dumps(result, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    else:
        render_text(result)


def main(argv: list[str] | None = None) -> int:
    try:
        command, positionals, paths, scope, flags, values = parse_args(sys.argv[1:] if argv is None else argv)
    except ValueError:
        print("agent-memory: Invalid usage. Run agent-memory --help.", file=sys.stderr)
        return 2
    if command == "help":
        print(USAGE)
        return 0
    home = Path.home()
    memory_root = home / ".agent-memory"
    extra = [expand_user_path(p, home) for p in paths]
    targets = list(dict.fromkeys([*default_targets(home), *extra]))
    try:
        if command == "init":
            init_memory(memory_root)
        elif command == "sync":
            sync_hooks(memory_root, targets, "--create-dirs" in flags)
        elif command == "status":
            print_result(flags, gather_status(memory_root, targets), print_status)
        elif command == "list":
            print_result(flags, gather_list(memory_root, scope), print_list)
        elif command == "search":
            print_result(flags, gather_search(memory_root, scope, positionals[0]), print_search)
        elif command == "doctor":
            result = gather_doctor(memory_root, targets)
            print_result(flags, result, print_doctor)
            return 0 if result["ok"] else 1
        elif command == "backup":
            backup(memory_root, "--init" in flags, values.get("--message"), "--no-commit" in flags)
        elif command == "export":
            export_playbook(memory_root, values["--out"], scope)
        elif command == "import":
            import_playbook(memory_root, positionals[0], scope, "--dry-run" in flags)
        elif command == "promote":
            promote(memory_root, *positionals)
        elif command == "uninstall":
            uninstall_hooks(memory_root, targets, "--purge" in flags)
    except (OSError, RuntimeError, UnicodeDecodeError) as error:
        message = str(error)
        if command in ("backup", "export", "import"):
            if message.startswith("Refusing symlink or junction"):
                message = "Refusing symlink or junction in memory store."
            elif message.startswith("Expected a "):
                message = "Unsafe entry in memory store."
            elif getattr(error, "errno", None):
                message = "Cannot access memory store or playbook file."
        print(f"agent-memory: {message}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
