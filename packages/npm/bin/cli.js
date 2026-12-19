#!/usr/bin/env node
import { randomInt, randomUUID } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const TEMPLATES_DIR = path.resolve(__dirname, '../templates');
const HOME = os.homedir();
const MEMORY_ROOT = path.join(HOME, '.agent-memory');
const GLOBAL_CASES_DIR = path.join(MEMORY_ROOT, '_global', 'cases');

const HELP_FLAGS = new Set(['--help', '-h']);
const WINDOWS_RETRY_CODES = new Set(['EPERM', 'EACCES', 'EBUSY']);
const GLOBAL_SCOPE = '_global';
const INDEX_HEADER = '# Global Error Index\n# Format: ID | Tool/Code | Keywords | Short Symptom\n';
const ID_PATTERN = 'E(?:-[0-9a-f]{4}|[0-9]{3})';
const CASE_ID = new RegExp(`^${ID_PATTERN}(?![\\s\\S])`, 'i');
const CASE_FILENAME = new RegExp(`^(${ID_PATTERN})-([^\\n]+)\\.md(?![\\s\\S])`, 'i');
const UTF8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
const PROMOTION_LOCK = path.join(MEMORY_ROOT, GLOBAL_SCOPE, '.promote.lock');
const STORE_CHANGED = 'Store changed during promotion. Run agent-memory doctor before retrying.';
const USAGE_ERROR = 'Invalid usage. Run agent-memory --help.';
const COMMANDS = new Map([
  ['init', [0, []]],
  ['sync', [0, ['--path', '--create-dirs']]],
  ['status', [0, ['--path']]],
  ['list', [0, ['--scope']]],
  ['search', [1, ['--scope']]],
  ['doctor', [0, ['--path']]],
  ['promote', [2, []]],
  ['uninstall', [0, ['--path', '--purge']]],
]);

const DEFAULT_TARGETS = [
  path.join(HOME, '.config', 'opencode', 'AGENTS.md'),
  path.join(HOME, '.gemini', 'GEMINI.md'),
  path.join(HOME, '.gemini', 'AGENTS.md'),
  path.join(HOME, '.gemini', 'config', 'AGENTS.md'),
  path.join(HOME, '.codex', 'AGENTS.md'),
  path.join(HOME, '.claude', 'CLAUDE.md'),
  path.join(HOME, '.pi', 'agent', 'AGENTS.md'),
  path.join(HOME, '.codeium', 'windsurf', 'memories', 'global_rules.md'),
];

function readTemplate(name) {
  return fs.readFileSync(path.join(TEMPLATES_DIR, name), 'utf8').trim();
}

function expandHome(targetPath) {
  if (targetPath === '~') return HOME;
  if (targetPath.startsWith('~/') || targetPath.startsWith('~\\')) {
    return path.join(HOME, targetPath.slice(2));
  }
  return targetPath;
}

function parseArgs(argv) {
  const [command = 'help', ...rest] = argv;
  if (command === 'help' || HELP_FLAGS.has(command)) return rest.length === 0 ? { command: 'help' } : null;
  if (!COMMANDS.has(command)) return null;
  const [operandCount, supportedFlags] = COMMANDS.get(command);
  const operands = [];
  const extraPaths = [];
  let scope = null;
  let purgeMemory = false;
  let createMissingParents = false;
  let endOptions = false;

  for (let i = 0; i < rest.length; i += 1) {
    const arg = rest[i];
    if (endOptions || !arg.startsWith('-')) {
      operands.push(arg);
      continue;
    }
    if (arg === '--') {
      endOptions = true;
      continue;
    }
    if (HELP_FLAGS.has(arg)) return { command: 'help' };
    const equals = arg.indexOf('=');
    const flag = equals < 0 ? arg : arg.slice(0, equals);
    if (!supportedFlags.includes(flag)) return null;
    if (flag === '--path' || flag === '--scope') {
      const value = equals < 0 ? rest[++i] : arg.slice(equals + 1);
      if (!value || (equals < 0 && value.startsWith('-'))) return null;
      if (flag === '--path') {
        extraPaths.push(path.resolve(expandHome(value)));
      } else {
        if (scope !== null || !validScope(value)) return null;
        scope = value;
      }
    } else {
      if (equals >= 0) return null;
      if (flag === '--purge') purgeMemory = true;
      if (flag === '--create-dirs') createMissingParents = true;
    }
  }

  if (operands.length !== operandCount) return null;
  if (command === 'search' && !trimWhitespace(operands[0])) return null;
  if (command === 'promote' && (!validScope(operands[0]) || operands[0] === GLOBAL_SCOPE || !CASE_ID.test(operands[1]))) {
    return null;
  }
  return { command, operands, extraPaths, scope, purgeMemory, createMissingParents };
}

function entry(filePath) {
  return fs.lstatSync(filePath, { bigint: true, throwIfNoEntry: false });
}

function storeEntry(filePath) {
  if (!isWithin(MEMORY_ROOT, filePath)) throw new Error(`Path is outside the memory store: ${filePath}`);
  if (filePath !== MEMORY_ROOT) {
    const parent = path.dirname(filePath);
    const parentEntry = storeEntry(parent);
    if (parentEntry && !parentEntry.isDirectory()) {
      throw new Error(`Expected a directory in the memory store: ${parent}`);
    }
  }
  const stat = entry(filePath);
  if (stat?.isSymbolicLink()) {
    throw new Error(`Refusing symlink or junction in memory store: ${filePath}`);
  }
  return stat;
}

function ensureStoreDirectory(dir) {
  if (dir !== MEMORY_ROOT) ensureStoreDirectory(path.dirname(dir));
  if (!storeEntry(dir)) {
    try {
      fs.mkdirSync(dir);
    } catch (error) {
      if (error.code !== 'EEXIST') throw error;
    }
  }
  if (!storeEntry(dir)?.isDirectory()) {
    throw new Error(`Expected a directory in the memory store: ${dir}`);
  }
}

function updateFileEntry(action) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return action();
    } catch (error) {
      if (process.platform !== 'win32' || attempt === 4 || !WINDOWS_RETRY_CODES.has(error.code)) {
        throw error;
      }
      // A Windows reader can temporarily block rename or removal by denying delete sharing.
      const wait = new Int32Array(new SharedArrayBuffer(4));
      Atomics.wait(wait, 0, 0, 25 * 2 ** attempt);
    }
  }
}

function atomicWrite(filePath, content, { store = false, createOnly = false } = {}) {
  function inspectFile() {
    const stat = store ? storeEntry(filePath) : entry(filePath);
    if (stat && !stat.isFile()) {
      throw new Error(`Expected a regular file: ${filePath}`);
    }
    return stat;
  }

  const existing = inspectFile();
  if (createOnly && existing) return false;

  const temp = path.join(path.dirname(filePath), `.agent-memory-${randomUUID()}.tmp`);
  let ownsTemp = false;
  try {
    const fd = fs.openSync(temp, 'wx', 0o600);
    ownsTemp = true;
    try {
      fs.writeFileSync(fd, content, 'utf8');
      if (existing && process.platform !== 'win32') {
        fs.fchmodSync(fd, Number(existing.mode & 0o777n));
      }
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }

    if (createOnly) {
      try {
        // Publishing a hard link makes the fully written file visible only if absent.
        updateFileEntry(() => {
          if (store) inspectFile();
          fs.linkSync(temp, filePath);
        });
      } catch (error) {
        if (error.code !== 'EEXIST') throw error;
        if (!inspectFile()) throw error;
        return false;
      }
    } else {
      // rename replaces existing files atomically on the same filesystem.
      updateFileEntry(() => {
        if (store) inspectFile();
        fs.renameSync(temp, filePath);
      });
      ownsTemp = false;
    }
    return true;
  } finally {
    if (ownsTemp) updateFileEntry(() => fs.unlinkSync(temp));
  }
}

function writeIfMissing(filePath, content) {
  const created = atomicWrite(filePath, content + '\n', { store: true, createOnly: true });
  console.log(`${created ? 'Created' : 'Preserved existing'}: ${filePath}`);
}

// Resolve existing aliases without losing the destination of a dangling link.
function resolveTarget(filePath) {
  try {
    return fs.realpathSync.native(filePath);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  const parent = path.dirname(filePath);
  if (parent === filePath) return filePath;
  if (entry(filePath)?.isSymbolicLink()) {
    return resolveTarget(path.resolve(parent, fs.readlinkSync(filePath)));
  }
  return path.join(resolveTarget(parent), path.basename(filePath));
}

function isWithin(root, target) {
  const relative = path.relative(root, target);
  return relative !== '..' && !relative.startsWith(`..${path.sep}`) && !path.isAbsolute(relative);
}

function hookTargets(extraPaths, reportIssue) {
  const targets = new Map();
  const resolvedRoot = resolveTarget(MEMORY_ROOT);
  const rootEntry = entry(resolvedRoot);

  function resolvesInsideStore(target) {
    if (isWithin(resolvedRoot, target)) return true;
    if (!rootEntry?.ino) return false;
    for (let current = target;; current = path.dirname(current)) {
      const candidate = entry(current);
      // On a case-insensitive filesystem, the real path may retain the caller's spelling.
      if (candidate?.isDirectory()
          && candidate.ino === rootEntry.ino && candidate.dev === rootEntry.dev) return true;
      if (path.dirname(current) === current) return false;
    }
  }

  for (const filePath of new Set([...DEFAULT_TARGETS, ...extraPaths])) {
    reportOrThrow(() => {
      if (isWithin(MEMORY_ROOT, filePath)) {
        throw new Error(`Refusing hook target inside the memory store: ${filePath}`);
      }
      const destination = path.join(resolveTarget(path.dirname(filePath)), path.basename(filePath));
      if (resolvesInsideStore(destination)) {
        throw new Error(`Refusing hook target inside the memory store: ${filePath}`);
      }
      const resolved = resolveTarget(destination);
      if (resolved !== destination && resolvesInsideStore(resolved)) {
        throw new Error(`Refusing hook target inside the memory store: ${filePath}`);
      }
      if (!targets.has(resolved)) targets.set(resolved, filePath);
    }, reportIssue);
  }
  return targets;
}

function stripHook(original) {
  const bom = original.startsWith('\uFEFF') ? '\uFEFF' : '';
  const content = original.slice(bom.length);
  const pairs = [];
  let start = -1;
  let firstSupersededStart = Infinity;
  let lastStrayEnd = -1;
  for (const match of content.matchAll(/(?<![^\n])<!-- AGENT-MEMORY:(START|END) -->(?:\r?\n|$)/g)) {
    if (match[1] === 'START') {
      if (start >= 0) firstSupersededStart = Math.min(firstSupersededStart, start);
      start = match.index;
    } else if (start >= 0) {
      pairs.push([start, match.index + match[0].length]);
      start = -1;
    } else {
      lastStrayEnd = match.index;
    }
  }

  let cleaned = bom;
  let cursor = 0;
  for (const [start, end] of pairs) {
    // Removing these pairs would turn unmatched markers into a new pair.
    if (start > firstSupersededStart && start < lastStrayEnd) continue;
    cleaned += content.slice(cursor, start);
    cursor = end;
    if (start === 0) {
      // The installed leading hook adds one blank separator line.
      if (content.startsWith('\r\n', cursor)) cursor += 2;
      else if (content.startsWith('\n', cursor)) cursor += 1;
    }
  }
  return cleaned + content.slice(cursor);
}

function initMemory() {
  ensureStoreDirectory(GLOBAL_CASES_DIR);
  writeIfMissing(path.join(MEMORY_ROOT, 'README.md'), readTemplate('README.md'));
  writeIfMissing(
    path.join(MEMORY_ROOT, 'MEMORY_PROTOCOL.md'),
    readTemplate('MEMORY_PROTOCOL.md')
  );
  writeIfMissing(
    path.join(MEMORY_ROOT, '_global', 'index.md'),
    INDEX_HEADER.slice(0, -1)
  );
}

function syncHooks({ extraPaths, createMissingParents }) {
  storeEntry(MEMORY_ROOT);
  const targets = hookTargets(extraPaths);
  initMemory();
  for (const template of ['README.md', 'MEMORY_PROTOCOL.md']) {
    const filePath = path.join(MEMORY_ROOT, template);
    const content = readTemplate(template) + '\n';
    if (!storeEntry(filePath) || fs.readFileSync(filePath, 'utf8') !== content) {
      atomicWrite(filePath, content, { store: true });
    }
  }
  const hookBlock = readTemplate('hook-block.md');

  for (const [resolved, filePath] of targets) {
    const parentDir = path.dirname(resolved);
    if (!fs.existsSync(parentDir)) {
      if (createMissingParents) {
        fs.mkdirSync(parentDir, { recursive: true });
      } else {
        continue;
      }
    }

    const existing = fs.existsSync(resolved)
      ? fs.readFileSync(resolved, 'utf8')
      : '';
    const cleaned = stripHook(existing);
    const bom = cleaned.startsWith('\uFEFF') ? '\uFEFF' : '';
    const rules = cleaned.slice(bom.length);
    const nextContent = `${bom}${hookBlock}\n${rules ? '\n' + rules : ''}`;

    if (nextContent !== existing) atomicWrite(resolved, nextContent);
    console.log(`Synced hook: ${filePath}`);
  }
}

function uninstallHooks({ extraPaths, purgeMemory }) {
  if (purgeMemory) storeEntry(MEMORY_ROOT);
  const targets = hookTargets(extraPaths);

  for (const [resolved, filePath] of targets) {
    if (!fs.existsSync(resolved)) continue;
    const existing = fs.readFileSync(resolved, 'utf8');
    const cleaned = stripHook(existing);
    if (cleaned !== existing) {
      atomicWrite(resolved, cleaned);
      console.log(`Removed hook from: ${filePath}`);
    }
  }

  if (purgeMemory && storeEntry(MEMORY_ROOT)) {
    fs.rmSync(MEMORY_ROOT, { recursive: true, force: true });
    console.log(`Deleted memory store: ${MEMORY_ROOT}`);
  }
}

function validScope(name) {
  return name === GLOBAL_SCOPE || (/^[a-z0-9]+(?:-[a-z0-9]+)*(?![\s\S])/.test(name)
    && !/^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])$/.test(name));
}

function checkedStoreEntry(filePath, directory = false) {
  const stat = storeEntry(filePath);
  if (stat && directory && !stat.isDirectory()) throw new Error(`Expected a directory in the memory store: ${filePath}`);
  if (stat && !directory && !stat.isFile()) throw new Error(`Expected a regular file: ${filePath}`);
  return stat;
}

function readUtf8(filePath, context) {
  const bytes = fs.readFileSync(filePath);
  try {
    return UTF8.decode(bytes);
  } catch (error) {
    throw new Error(`Invalid UTF-8 in ${context}: ${filePath}`, { cause: error });
  }
}

function readStoreFile(filePath) {
  return checkedStoreEntry(filePath) ? readUtf8(filePath, 'memory store') : null;
}

function readHookFile(resolved, original) {
  const stat = entry(resolved);
  if (!stat) return null;
  if (!stat.isFile()) throw new Error(`Expected a regular hook file: ${original}`);
  return readUtf8(resolved, 'hook file');
}

function splitLines(text) {
  return text.match(/[^\n]*\n|[^\n]+$/g) ?? [];
}

function trimWhitespace(text) {
  return text.replace(/^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu, '');
}

function canonicalId(id) {
  return id.slice(0, 2).toUpperCase() + id.slice(2).toLowerCase();
}

function parseIndex(text) {
  const bom = text.startsWith('\uFEFF') ? '\uFEFF' : '';
  const lines = splitLines(text.slice(bom.length));
  const rows = [];
  for (const [position, raw] of lines.entries()) {
    const content = trimWhitespace(raw);
    if (!content || content.startsWith('#')) continue;
    const fields = content.split('|').map(trimWhitespace);
    if ([3, 4].includes(fields.length) && CASE_ID.test(fields[0])) {
      rows.push({ position, fields, id: fields[0].toLowerCase() });
    }
  }
  return { bom, lines, rows };
}

function reportOrThrow(action, reportIssue) {
  try {
    return action();
  } catch (error) {
    if (!reportIssue) throw error;
    reportIssue(error.message);
    return null;
  }
}

function findScopes(filter, reportIssue) {
  if (!reportOrThrow(() => checkedStoreEntry(MEMORY_ROOT, true), reportIssue)) return [];
  if (filter !== null) {
    const scopePath = path.join(MEMORY_ROOT, filter);
    return reportOrThrow(() => checkedStoreEntry(scopePath, true), reportIssue) ? [filter] : [];
  }
  const entries = reportOrThrow(() => fs.readdirSync(MEMORY_ROOT, { withFileTypes: true }), reportIssue) ?? [];
  const names = entries.filter(item => validScope(item.name)
    && (item.isDirectory() || item.isSymbolicLink())).map(item => item.name);
  const sorted = names.filter(name => name !== GLOBAL_SCOPE).sort();
  if (names.includes(GLOBAL_SCOPE)) sorted.unshift(GLOBAL_SCOPE);
  return sorted.filter(name => reportOrThrow(() => checkedStoreEntry(path.join(MEMORY_ROOT, name), true), reportIssue));
}

function findCases(casesPath, reportIssue) {
  if (!reportOrThrow(() => checkedStoreEntry(casesPath, true), reportIssue)) return [];
  const names = reportOrThrow(() => fs.readdirSync(casesPath), reportIssue) ?? [];
  return names.filter(name => name.endsWith('.md'))
    .sort((left, right) => Buffer.compare(Buffer.from(left), Buffer.from(right)))
    .flatMap(name => {
      const filePath = path.join(casesPath, name);
      if (!reportOrThrow(() => checkedStoreEntry(filePath), reportIssue)) return [];
      const id = CASE_FILENAME.exec(name)?.[1] ?? null;
      return [{ name, filePath, id, key: id?.toLowerCase() ?? null }];
    });
}

function readScope(scope, reportIssue) {
  const scopePath = path.join(MEMORY_ROOT, scope);
  const indexPath = path.join(scopePath, 'index.md');
  const casesPath = path.join(scopePath, 'cases');
  const indexText = reportOrThrow(() => readStoreFile(indexPath), reportIssue);
  return { indexPath, indexText, index: parseIndex(indexText ?? ''), casesPath, cases: findCases(casesPath, reportIssue) };
}

function showStatus({ extraPaths }) {
  const exists = Boolean(checkedStoreEntry(MEMORY_ROOT, true));
  console.log(`Memory store exists: ${exists} (${MEMORY_ROOT})`);
  if (exists) {
    console.log('Scopes:');
    for (const scope of findScopes(null)) {
      const cases = findCases(path.join(MEMORY_ROOT, scope, 'cases'));
      console.log(`  ${scope}: ${cases.length} case(s)`);
    }
  }
  for (const [resolved, original] of hookTargets(extraPaths)) {
    const content = readHookFile(resolved, original);
    if (content === null) continue;
    const hasHook = stripHook(content) !== content;
    console.log(`[${hasHook ? 'HOOKED' : 'PLAIN '}] ${original}`);
  }
}

function listCases({ scope: filter }) {
  const scopes = findScopes(filter);
  if (scopes.length === 0) console.log('No scopes found.');
  for (const scope of scopes) {
    const { index } = readScope(scope);
    console.log(`${scope}:`);
    if (index.rows.length === 0) console.log('  No indexed cases.');
    for (const { fields } of index.rows) console.log(`  ${fields.join(' | ')}`);
  }
}

function searchCases({ scope: filter, operands }) {
  const query = operands[0].toLowerCase();
  let found = false;
  for (const scope of findScopes(filter)) {
    const { index, cases } = readScope(scope);
    const matchingCases = cases.filter(item => readStoreFile(item.filePath)?.toLowerCase().includes(query));
    const matchingIds = new Set(matchingCases.map(item => item.key));
    const displayedIds = new Set();
    for (const row of index.rows) {
      const raw = index.lines[row.position];
      if (matchingIds.has(row.id) || raw.toLowerCase().includes(query)) {
        console.log(`${scope} | ${row.fields.join(' | ')}`);
        displayedIds.add(row.id);
        found = true;
      }
    }
    for (const item of matchingCases) {
      if (displayedIds.has(item.key)) continue;
      console.log(`${scope} | ${item.id ?? item.name} | Case file: ${item.name}`);
      found = true;
    }
  }
  if (!found) console.log('No matches found');
}

const REDACTION_PATTERNS = [
  ['credential', /[a-z][a-z0-9+.-]*:\/\/[^ \t\n\r\f\v:/@<>]+:[^ \t\n\r\f\v/@<>]+@[^ \t\n\r\f\v/@<>]+/i],
  ['private key', /-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----/],
  ['token', /\b(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|AKIA[A-Z0-9]{16})\b/],
  ['home path', /(?:\b[A-Za-z]:[\\/]Users[\\/]|\/(?:Users|home)\/)[^ \t\n\r\f\v/\\<>]+/i],
];

function checkRedaction(relativePath, lines, reportIssue) {
  for (const [position, line] of lines.entries()) {
    for (const [kind, pattern] of REDACTION_PATTERNS) {
      if (pattern.test(line)) reportIssue(`Potential unredacted ${kind} in ${relativePath}:${position + 1}`);
    }
  }
}

function malformedHooks(original) {
  let open = false;
  for (const line of splitLines(original.replace(/^\uFEFF/, ''))) {
    if (!/<!--[ \t\n\r\f\v]*AGENT-MEMORY[ \t\n\r\f\v]*:[ \t\n\r\f\v]*(?:START|END)\b/i.test(line)) continue;
    const marker = line.replace(/\r?\n$/, '');
    if (marker === '<!-- AGENT-MEMORY:START -->' && !open) open = true;
    else if (marker === '<!-- AGENT-MEMORY:END -->' && open) open = false;
    else return true;
  }
  return open;
}

function checkScope(scope, reportIssue) {
  const { indexText, index, cases } = readScope(scope, reportIssue);
  const caseIds = new Set(cases.map(item => item.key));
  const indexIds = new Set();
  for (const { id } of index.rows) {
    if (indexIds.has(id)) reportIssue(`Duplicate index ID ${canonicalId(id)} in ${scope}`);
    else if (!caseIds.has(id)) reportIssue(`Missing case file for ${canonicalId(id)} in ${scope}`);
    indexIds.add(id);
  }
  if (indexText !== null) checkRedaction(`${scope}/index.md`, index.lines, reportIssue);

  const seen = new Set();
  for (const item of cases) {
    const relativePath = `${scope}/cases/${item.name}`;
    if (item.key !== null && seen.has(item.key)) reportIssue(`Duplicate case ID ${canonicalId(item.key)} in ${scope}`);
    if (!indexIds.has(item.key)) reportIssue(`Orphan case file ${relativePath}`);
    seen.add(item.key);

    const content = reportOrThrow(() => readStoreFile(item.filePath), reportIssue);
    if (content === null) continue;
    const lines = splitLines(content);
    if (lines.length > 20) reportIssue(`${relativePath} exceeds 20 lines (${lines.length})`);
    checkRedaction(relativePath, lines, reportIssue);
  }
}

function doctor({ extraPaths }) {
  const issues = new Set();
  const reportIssue = issue => issues.add(issue);
  let safeRoot = true;
  reportOrThrow(() => checkedStoreEntry(MEMORY_ROOT, true), error => {
    safeRoot = false;
    reportIssue(error);
  });
  if (safeRoot) {
    for (const [relativePath, directory] of [['README.md', false], ['MEMORY_PROTOCOL.md', false],
      ['_global/index.md', false], ['_global/cases', true]]) {
      reportOrThrow(() => {
        if (!checkedStoreEntry(path.join(MEMORY_ROOT, relativePath), directory)) reportIssue(`Missing ${relativePath}`);
      }, reportIssue);
    }
    reportOrThrow(() => {
      const globalPath = path.dirname(PROMOTION_LOCK);
      if (checkedStoreEntry(globalPath, true) && entry(PROMOTION_LOCK)) reportIssue('Promotion lock exists in _global');
    }, reportIssue);
    for (const scope of findScopes(null, reportIssue)) checkScope(scope, reportIssue);
    const targets = reportOrThrow(() => hookTargets(extraPaths, reportIssue), reportIssue) ?? [];
    for (const [resolved, original] of targets) {
      reportOrThrow(() => {
        const content = readHookFile(resolved, original);
        if (content !== null && malformedHooks(content)) reportIssue(`Malformed hook markers in ${original}`);
      }, reportIssue);
    }
  }
  for (const issue of issues) console.log(`Issue: ${issue}`);
  console.log(issues.size === 0 ? 'No issues found.' : `Doctor found ${issues.size} issue(s).`);
  return issues.size === 0 ? 0 : 1;
}

function preparePromotion(scope, id) {
  const source = readScope(scope);
  const key = id.toLowerCase();
  const rows = source.index.rows.filter(row => row.id === key);
  const cases = source.cases.filter(item => item.key === key);
  if (rows.length > 1 || cases.length > 1) {
    throw new Error(`Ambiguous source ${scope}/${id}. Run agent-memory doctor to resolve the ambiguity.`);
  }
  const [sourceCase] = cases;
  const text = sourceCase ? readStoreFile(sourceCase.filePath) : null;
  if (rows.length !== 1 || text === null) {
    throw new Error(`Case ${scope}/${id} must have an index row and case file. Run agent-memory doctor.`);
  }
  const global = readScope(GLOBAL_SCOPE);
  if (global.indexText === null || !checkedStoreEntry(global.casesPath, true)) {
    throw new Error('Global index and cases directory are required. Run agent-memory doctor.');
  }
  return { source, global, sourceCase, text, row: rows[0] };
}

function choosePromotionId(id, global) {
  const occupied = new Set([...global.index.rows.map(row => row.id), ...global.cases.map(item => item.key)]);
  if (!occupied.has(id.toLowerCase())) return id;
  const start = randomInt(0x10000);
  for (let offset = 0; offset < 0x10000; offset += 1) {
    const candidate = `E-${((start + offset) % 0x10000).toString(16).padStart(4, '0')}`;
    if (!occupied.has(candidate.toLowerCase())) return candidate;
  }
  throw new Error('No free case ID in _global.');
}

function preferredEnding(lines) {
  return lines.find(line => line.endsWith('\n'))?.endsWith('\r\n') ? '\r\n' : '\n';
}

function promotedCase(text, scope, sourceId, destinationId, slug) {
  const bom = text.startsWith('\uFEFF') ? '\uFEFF' : '';
  const lines = splitLines(text.slice(bom.length));
  const newline = preferredEnding(lines);
  const headingPattern = new RegExp(`^(#[ \\t]+)${sourceId}([ \\t]*:)`, 'i');
  const heading = lines.findIndex(line => headingPattern.test(line));
  const remap = sourceId !== destinationId;
  if (remap && heading >= 0) lines[heading] = lines[heading].replace(headingPattern, `$1${destinationId}$2`);
  if (remap && heading < 0) lines.unshift(`# ${destinationId}: ${slug}${newline}`);

  const scopeLine = new RegExp(`^(- Scope:[ \\t]*)${scope}([ \\t]*)(\\r?\\n)?(?![\\s\\S])`);
  let updated = false;
  for (const [position, line] of lines.entries()) {
    if (!scopeLine.test(line)) continue;
    lines[position] = line.replace(scopeLine, '$1_global$2$3');
    updated = true;
  }
  if (!updated) {
    const position = Math.max(0, heading) + (lines.length ? 1 : 0);
    if (position > 0 && !lines[position - 1].endsWith('\n')) lines[position - 1] += newline;
    lines.splice(position, 0, `- Scope: _global${newline}`);
  }
  return bom + lines.join('');
}

function appendedIndex(text, index, row) {
  const newline = preferredEnding(index.lines);
  const separator = index.lines.length && !text.endsWith('\n') ? newline : '';
  return text + separator + row.replace(/\r?\n$/, '') + newline;
}

function requireStoreContent(filePath, expected) {
  if (readStoreFile(filePath) !== expected) {
    throw new Error(STORE_CHANGED);
  }
}

function removeStoreFile(filePath, expected) {
  updateFileEntry(() => {
    requireStoreContent(filePath, expected);
    fs.unlinkSync(filePath);
  });
}

function performPromotion(scope, id, destinationId, plan) {
  const { source, global, sourceCase, text, row } = plan;
  const remap = id !== destinationId;
  const slug = sourceCase.name.slice(sourceCase.id.length + 1, -3);
  const destination = path.join(global.casesPath, remap ? `${destinationId}-${slug}.md` : sourceCase.name);
  const caseText = promotedCase(text, scope, id, destinationId, slug);
  const raw = source.index.lines[row.position];
  const newRow = remap ? raw.replace(new RegExp(`^(\\s*)${id}`, 'i'), `$1${destinationId}`) : raw;
  const globalIndex = appendedIndex(global.indexText, global.index, newRow);
  const sourceIndex = source.index.bom + source.index.lines.filter((_, i) => i !== row.position).join('');

  let stage = 'writing the global case file';
  let destinationWritten = false;
  let globalUpdated = false;
  let sourceRemoved = false;
  try {
    requireStoreContent(source.indexPath, source.indexText);
    requireStoreContent(sourceCase.filePath, text);
    destinationWritten = atomicWrite(destination, caseText, { store: true, createOnly: true });
    if (!destinationWritten) throw new Error(STORE_CHANGED);

    stage = 'updating the global index';
    requireStoreContent(global.indexPath, global.indexText);
    atomicWrite(global.indexPath, globalIndex, { store: true });
    globalUpdated = true;

    stage = 'removing the source case file';
    requireStoreContent(source.indexPath, source.indexText);
    removeStoreFile(sourceCase.filePath, text);
    sourceRemoved = true;

    stage = 'updating the source index';
    requireStoreContent(source.indexPath, source.indexText);
    atomicWrite(source.indexPath, sourceIndex, { store: true });
  } catch (error) {
    let recovery = '';
    try {
      if (sourceRemoved && !atomicWrite(sourceCase.filePath, text, { store: true, createOnly: true })) {
        requireStoreContent(sourceCase.filePath, text);
      }
      if (globalUpdated) {
        requireStoreContent(global.indexPath, globalIndex);
        atomicWrite(global.indexPath, global.indexText, { store: true });
      }
      if (destinationWritten) removeStoreFile(destination, caseText);
    } catch {
      recovery = ' Recovery incomplete. Run agent-memory doctor.';
    }
    throw new Error(`Promotion failed while ${stage}: ${error.message}${recovery}`, { cause: error });
  }
}

function promote({ operands: [scope, rawId] }) {
  const id = canonicalId(rawId);
  preparePromotion(scope, id);
  try {
    fs.mkdirSync(PROMOTION_LOCK);
  } catch (error) {
    if (error.code !== 'EEXIST') throw error;
    throw new Error('Promotion lock exists. Run agent-memory doctor before retrying.', { cause: error });
  }
  const lock = checkedStoreEntry(PROMOTION_LOCK, true);
  if (!lock) throw new Error(STORE_CHANGED);
  let destinationId;
  try {
    const plan = preparePromotion(scope, id);
    destinationId = choosePromotionId(id, plan.global);
    performPromotion(scope, id, destinationId, plan);
  } finally {
    updateFileEntry(() => {
      const current = checkedStoreEntry(PROMOTION_LOCK, true);
      if (current?.dev === lock.dev && current.ino === lock.ino) fs.rmdirSync(PROMOTION_LOCK);
    });
  }
  if (id !== destinationId) console.log(`Remapped ID ${id} to ${destinationId}.`);
  console.log(`Promoted ${scope}/${id} to ${GLOBAL_SCOPE}/${destinationId}.`);
}

function printHelp() {
  console.log(`Usage:
  agent-memory init
  agent-memory sync [--path <config-file>] [--create-dirs]
  agent-memory status [--path <config-file>]
  agent-memory list [--scope <scope>]
  agent-memory search <query> [--scope <scope>]
  agent-memory doctor [--path <config-file>]
  agent-memory promote <project-slug> <ID>
  agent-memory uninstall [--path <config-file>] [--purge]
  agent-memory help | --help | -h`);
}

function run(options) {
  switch (options.command) {
    case 'init':
      initMemory();
      break;
    case 'sync':
      syncHooks(options);
      break;
    case 'status':
      showStatus(options);
      break;
    case 'list':
      listCases(options);
      break;
    case 'search':
      searchCases(options);
      break;
    case 'doctor':
      return doctor(options);
    case 'promote':
      promote(options);
      break;
    case 'uninstall':
      uninstallHooks(options);
      break;
    case 'help':
      printHelp();
  }
  return 0;
}

try {
  const options = parseArgs(process.argv.slice(2));
  if (options) {
    process.exitCode = run(options);
  } else {
    console.error(`agent-memory: ${USAGE_ERROR}`);
    process.exitCode = 2;
  }
} catch (error) {
  console.error(`agent-memory: ${error.message}`);
  process.exitCode = 1;
}
