from __future__ import annotations

import os
import re
import secrets
import shutil
import stat
import sys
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

def config_targets(memory_root: Path, targets: list[Path]) -> list[Path]:
    return list(resolved_hook_targets(memory_root, targets))

def resolved_hook_targets(memory_root: Path, targets: list[Path], report=None) -> dict[Path, Path]:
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

    resolved_targets = {}
    for file_path in targets:
        try:
            absolute = Path(os.path.abspath(file_path))
            resolved = file_path.resolve()
            if (
                absolute.is_relative_to(memory_root)
                or points_inside_store(resolved)
                or points_inside_store(file_path.parent.resolve())
            ):
                raise OSError(f"Refusing hook target inside the memory store: {file_path}")
        except (OSError, RuntimeError) as error:
            if report is None:
                raise
            report(str(error))
            continue
        resolved_targets.setdefault(resolved, file_path)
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
    exists = validate_store_path(memory_root, memory_root, directory=True) is not None
    print(f"Memory store exists: {str(exists).lower()} ({memory_root})")
    if exists:
        print("Scopes:")
        for name in scope_names(memory_root):
            count = len(list_case_files(memory_root, memory_root / name / "cases"))
            print(f"  {name}: {count} case(s)")
    for file_path, content in read_hooks(memory_root, targets):
        has_hook = strip_hook(content) != content
        print(f"[{'HOOKED' if has_hook else 'PLAIN '}] {file_path}")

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

def list_cases(memory_root: Path, selected_scope: str | None) -> None:
    names = scope_names(memory_root, selected_scope)
    if not names:
        print("No scopes found.")
    for name in names:
        scope = read_scope(memory_root, name)
        print(f"{name}:")
        if not scope.rows:
            print("  No indexed cases.")
        for row in scope.rows:
            print("  " + " | ".join(row.fields))

def search_cases(memory_root: Path, selected_scope: str | None, query: str) -> None:
    needle = query.lower()
    found = False
    for name in scope_names(memory_root, selected_scope):
        scope = read_scope(memory_root, name)
        index_lines = scope.index.removeprefix(UTF8_BOM).split("\n") if scope.index is not None else []
        matching_cases = []
        for case in scope.cases:
            body = read_store_file(memory_root, case.path)
            if body is not None and needle in body.lower():
                matching_cases.append(case)
        matched_ids = {case.case_id for case in matching_cases}
        returned_ids = set()
        for row in scope.rows:
            if row.case_id in matched_ids or needle in index_lines[row.line].lower():
                print(f"{name} | " + " | ".join(row.fields))
                returned_ids.add(row.case_id)
                found = True
        for case in matching_cases:
            if case.case_id not in returned_ids:
                identity = case.display_id or case.path.name
                print(f"{name} | {identity} | Case file: {case.path.name}")
                found = True
    if not found:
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
                report(f"Potential unredacted {kind} in {relative_path}:{number}")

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
            report(f"Duplicate index ID {row.case_id} in {name}")
            duplicate_rows.add(row.case_id)
        if row.case_id not in indexed and row.case_id not in case_ids:
            report(f"Missing case file for {row.case_id} in {name}")
        indexed.add(row.case_id)
    if index is not None:
        suspicious_lines(index.removeprefix(UTF8_BOM), f"{name}/index.md", report)

    seen_cases = set()
    duplicate_cases = set()
    for case in cases:
        relative = f"{name}/cases/{case.path.name}"
        if case.case_id is not None:
            if case.case_id in seen_cases and case.case_id not in duplicate_cases:
                report(f"Duplicate case ID {case.case_id} in {name}")
                duplicate_cases.add(case.case_id)
            seen_cases.add(case.case_id)
        if case.case_id not in indexed:
            report(f"Orphan case file {relative}")
        try:
            content = read_store_file(memory_root, case.path)
        except OSError as error:
            report(str(error))
            continue
        if content is not None:
            lines = len(split_lines(content))
            if lines > 20:
                report(f"{relative} exceeds 20 lines ({lines})")
            suspicious_lines(content, relative, report)

def doctor(memory_root: Path, targets: list[Path]) -> int:
    issues = []
    report = issues.append
    try:
        validate_store_path(memory_root, memory_root, directory=True)
    except OSError as error:
        report(str(error))
    else:
        for relative, directory in (("README.md", False), ("MEMORY_PROTOCOL.md", False),
                                    ("_global/index.md", False), ("_global/cases", True)):
            try:
                if validate_store_path(memory_root, memory_root / relative, directory=directory) is None:
                    report(f"Missing {relative}")
            except OSError as error:
                report(str(error))
        try:
            global_path = memory_root / "_global"
            if validate_store_path(memory_root, global_path, directory=True) and os.path.lexists(global_path / ".promote.lock"):
                report("Promotion lock exists in _global")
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
                    report(f"Malformed hook markers in {target}")
        except (OSError, RuntimeError) as error:
            report(str(error))
    for issue in dict.fromkeys(issues):
        print(f"Issue: {issue}")
    count = len(set(issues))
    print(f"Doctor found {count} issue(s)." if count else "No issues found.")
    return int(bool(count))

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

def plan_promotion(project: str, case_id: str, source: Scope, row: IndexRow, case: CaseFile,
                   content: str, global_scope: Scope) -> Promotion:
    assert source.index is not None and global_scope.index is not None
    occupied = {row.case_id for row in global_scope.rows} | {item.case_id for item in global_scope.cases}
    destination_id = case_id
    if case_id in occupied:
        start = secrets.randbelow(0x10000)
        for offset in range(0x10000):
            candidate = f"E-{(start + offset) % 0x10000:04x}"
            if candidate not in occupied:
                destination_id = candidate
                break
        else:
            raise OSError("No free case ID in _global.")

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

def promote(memory_root: Path, project: str, case_id: str) -> None:
    case_id = normalize_id(case_id)
    prepare_promotion(memory_root, project, case_id)
    lock = memory_root / "_global" / ".promote.lock"
    validate_store_path(memory_root, lock.parent, directory=True)
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise OSError("Promotion lock exists. Run agent-memory doctor before retrying.") from error
    owner = lock.lstat()
    try:
        plan = plan_promotion(project, case_id, *prepare_promotion(memory_root, project, case_id))
        apply_promotion(memory_root, plan)
    finally:
        current = validate_store_path(memory_root, lock, directory=True)
        if current is not None and os.path.samestat(owner, current):
            lock.rmdir()
    if plan.destination_id != case_id:
        print(f"Remapped ID {case_id} to {plan.destination_id}.")
    print(f"Promoted {project}/{case_id} to _global/{plan.destination_id}.")

USAGE = """Usage:
  agent-memory init
  agent-memory sync [--path <config-file>] [--create-dirs]
  agent-memory status [--path <config-file>]
  agent-memory list [--scope <scope>]
  agent-memory search <query> [--scope <scope>]
  agent-memory doctor [--path <config-file>]
  agent-memory promote <project-slug> <ID>
  agent-memory uninstall [--path <config-file>] [--purge]
  agent-memory help | --help | -h"""

COMMANDS = {
    "init": (0, ()),
    "sync": (0, ("--path", "--create-dirs")),
    "status": (0, ("--path",)),
    "list": (0, ("--scope",)),
    "search": (1, ("--scope",)),
    "doctor": (0, ("--path",)),
    "promote": (2, ()),
    "uninstall": (0, ("--path", "--purge")),
}

def parse_args(argv: list[str]) -> tuple[str, list[str], list[str], str | None, set[str]]:
    command, *tokens = argv or ["help"]
    help_flags = ("help", "--help", "-h")
    if command in help_flags and not tokens:
        return "help", [], [], None, set()
    if command not in COMMANDS:
        raise ValueError
    count, allowed = COMMANDS[command]
    positionals, paths, flags = [], [], set()
    scope = None
    options = True
    args = iter(tokens)
    for token in args:
        if options and token == "--":
            options = False
        elif options and token in ("--help", "-h"):
            return "help", [], [], None, set()
        elif options and token.startswith("-"):
            flag, equals, value = token.partition("=")
            if flag not in allowed:
                raise ValueError
            if flag in ("--path", "--scope"):
                if not equals:
                    value = next(args, "")
                    if value.startswith("-"):
                        raise ValueError
                if not value:
                    raise ValueError
                if flag == "--path":
                    paths.append(value)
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
    if command == "promote":
        project, case_id = positionals
        if project == "_global" or not valid_scope(project) or not ID_PATTERN.fullmatch(case_id):
            raise ValueError
    return command, positionals, paths, scope, flags

def main(argv: list[str] | None = None) -> int:
    try:
        command, positionals, paths, scope, flags = parse_args(sys.argv[1:] if argv is None else argv)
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
            show_status(memory_root, targets)
        elif command == "list":
            list_cases(memory_root, scope)
        elif command == "search":
            search_cases(memory_root, scope, positionals[0])
        elif command == "doctor":
            return doctor(memory_root, targets)
        elif command == "promote":
            promote(memory_root, *positionals)
        elif command == "uninstall":
            uninstall_hooks(memory_root, targets, "--purge" in flags)
    except (OSError, RuntimeError, UnicodeDecodeError) as error:
        print(f"agent-memory: {error}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
