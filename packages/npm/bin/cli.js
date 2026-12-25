#!/usr/bin/env node
import { randomInt, randomUUID } from 'node:crypto';
import { spawnSync } from 'node:child_process';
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
  ['status', [0, ['--path', '--json']]],
  ['list', [0, ['--scope', '--json']]],
  ['search', [1, ['--scope', '--json']]],
  ['doctor', [0, ['--path', '--json']]],
  ['backup', [0, ['--init', '--message', '--no-commit']]],
  ['export', [0, ['--out', '--scope']]],
  ['import', [1, ['--scope', '--dry-run']]],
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
  const options = {};
  let json = false;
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
    if (['--path', '--scope', '--out', '--message'].includes(flag)) {
      const value = equals < 0 ? rest[++i] : arg.slice(equals + 1);
      if (!value || (equals < 0 && value.startsWith('-'))) return null;
      if (flag === '--path') {
        extraPaths.push(path.resolve(expandHome(value)));
      } else if (flag === '--out' || flag === '--message') {
        const key = flag.slice(2);
        if (options[key] !== undefined || !trimWhitespace(value)) return null;
        options[key] = value;
      } else {
        if (scope !== null || !validScope(value)) return null;
        scope = value;
      }
    } else {
      if (equals >= 0) return null;
      if (flag === '--init') options.init = true;
      if (flag === '--no-commit') options.noCommit = true;
      if (flag === '--dry-run') options.dryRun = true;
      if (flag === '--json') json = true;
      if (flag === '--purge') purgeMemory = true;
      if (flag === '--create-dirs') createMissingParents = true;
    }
  }

  if (operands.length !== operandCount) return null;
  if (command === 'export' && !options.out) return null;
  if (['search', 'import'].includes(command) && !trimWhitespace(operands[0])) return null;
  if (command === 'promote' && (!validScope(operands[0]) || operands[0] === GLOBAL_SCOPE || !CASE_ID.test(operands[1]))) {
    return null;
  }
  return { ...options, command, operands, extraPaths, scope, json, purgeMemory, createMissingParents };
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

function resolvesInsideStore(resolvedRoot, rootEntry, target) {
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

function registryPaths() {
  let content;
  try {
    content = readStoreFile(path.join(MEMORY_ROOT, 'config.json'));
  } catch (error) {
    const message = error.message.replace('Refusing symlink or junction in memory store:',
      'Refusing symlink or junction in the memory store:');
    throw new Error(`Cannot safely read config.json: ${message}`, { cause: error });
  }
  if (content === null) return [];
  let config;
  try {
    config = JSON.parse(content);
  } catch {
    throw new Error('Invalid JSON in config.json.');
  }
  if (!config || Object.keys(config).length !== 1 || !Array.isArray(config.extraPaths)
      || config.extraPaths.some(value => typeof value !== 'string' || !trimWhitespace(value)
        || /[\u0000\uD800-\uDFFF]/u.test(value))) {
    throw new Error('Invalid config.json schema: expected an object with an extraPaths array of non-empty path strings.');
  }
  return config.extraPaths.map(value => path.resolve(expandHome(value)));
}

function hookTargets(extraPaths, reportIssue) {
  const targets = new Map();
  const resolvedRoot = resolveTarget(MEMORY_ROOT);
  const rootEntry = entry(resolvedRoot);

  const registered = new Set(reportOrThrow(registryPaths, reportIssue, 'config_error') ?? []);
  for (const filePath of new Set([...DEFAULT_TARGETS, ...extraPaths, ...registered])) {
    const origin = registered.has(filePath) ? ' from config.json' : '';
    reportOrThrow(() => {
      if (isWithin(MEMORY_ROOT, filePath)) {
        throw new Error(`Refusing hook target inside the memory store${origin}: ${filePath}`);
      }
      const destination = path.join(resolveTarget(path.dirname(filePath)), path.basename(filePath));
      if (resolvesInsideStore(resolvedRoot, rootEntry, destination)) {
        throw new Error(`Refusing hook target inside the memory store${origin}: ${filePath}`);
      }
      const resolved = resolveTarget(destination);
      if (resolved !== destination && resolvesInsideStore(resolvedRoot, rootEntry, resolved)) {
        throw new Error(`Refusing hook target inside the memory store${origin}: ${filePath}`);
      }
      if (!targets.has(resolved)) targets.set(resolved, filePath);
    }, reportIssue, registered.has(filePath) ? 'config_error' : 'hook_error');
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

function reportOrThrow(action, reportIssue, type = 'store_error') {
  try {
    return action();
  } catch (error) {
    if (!reportIssue) throw error;
    reportIssue(error.message, type);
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

function gatherStatus({ extraPaths }) {
  const storeExists = Boolean(checkedStoreEntry(MEMORY_ROOT, true));
  const scopes = findScopes(null).map(scope => ({
    scope, caseCount: findCases(path.join(MEMORY_ROOT, scope, 'cases')).length,
  }));
  const targets = [];
  for (const [resolved, original] of hookTargets(extraPaths)) {
    const content = readHookFile(resolved, original);
    if (content !== null) {
      targets.push({ path: original, status: stripHook(content) !== content ? 'hooked' : 'plain' });
    }
  }
  return { storeExists, storePath: MEMORY_ROOT, scopes, targets };
}

function printStatus({ storeExists, storePath, scopes, targets }) {
  console.log(`Memory store exists: ${storeExists} (${storePath})`);
  if (storeExists) {
    console.log('Scopes:');
    for (const { scope, caseCount } of scopes) console.log(`  ${scope}: ${caseCount} case(s)`);
  }
  for (const target of targets) console.log((target.status === 'hooked' ? '[HOOKED] ' : '[PLAIN ] ') + target.path);
}

function gatherList({ scope: scopeFilter }) {
  const storeExists = Boolean(checkedStoreEntry(MEMORY_ROOT, true));
  const scopes = findScopes(scopeFilter).map(scope => {
    const { index } = readScope(scope);
    const entries = index.rows.map(({ fields, position }) => {
      const [id, ...rest] = fields;
      const [tool, keywords, symptom] = rest.length === 3 ? rest : [null, ...rest];
      return { id, tool, keywords, symptom, raw: index.lines[position].replace(/\r?\n$/, '') };
    });
    return { scope, entries };
  });
  return { storeExists, scopeFilter, scopes };
}

function printList({ scopes }) {
  if (scopes.length === 0) console.log('No scopes found.');
  for (const { scope, entries } of scopes) {
    console.log(`${scope}:`);
    if (entries.length === 0) console.log('  No indexed cases.');
    for (const { id, tool, keywords, symptom } of entries) {
      const fields = tool === null ? [id, keywords, symptom] : [id, tool, keywords, symptom];
      console.log('  ' + fields.join(' | '));
    }
  }
}

function gatherSearch({ scope: scopeFilter, operands: [query] }) {
  const needle = query.toLowerCase();
  const matches = [];
  for (const scope of findScopes(scopeFilter)) {
    const { index, cases } = readScope(scope);
    const matchingCases = cases.filter(item => readStoreFile(item.filePath)?.toLowerCase().includes(needle));
    const matchingIds = new Set(matchingCases.map(item => item.key));
    const displayedIds = new Set();
    for (const row of index.rows) {
      const raw = index.lines[row.position];
      if (matchingIds.has(row.id) || raw.toLowerCase().includes(needle)) {
        matches.push({ scope, id: row.fields[0], source: 'index', file: null, summary: row.fields.join(' | ') });
        displayedIds.add(row.id);
      }
    }
    for (const item of matchingCases) {
      if (displayedIds.has(item.key)) continue;
      matches.push({ scope, id: item.id, source: 'case', file: item.name, summary: `Case file: ${item.name}` });
    }
  }
  return { query, scopeFilter, matches };
}

function printSearch({ matches }) {
  for (const { scope, id, source, file, summary } of matches) {
    console.log([scope, ...(source === 'case' ? [id ?? file] : []), summary].join(' | '));
  }
  if (matches.length === 0) console.log('No matches found');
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
      if (pattern.test(line)) reportIssue(`Potential unredacted ${kind} in ${relativePath}:${position + 1}`, 'redaction');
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
    if (indexIds.has(id)) reportIssue(`Duplicate index ID ${canonicalId(id)} in ${scope}`, 'duplicate_index_id');
    else if (!caseIds.has(id)) reportIssue(`Missing case file for ${canonicalId(id)} in ${scope}`, 'missing_case');
    indexIds.add(id);
  }
  if (indexText !== null) checkRedaction(`${scope}/index.md`, index.lines, reportIssue);

  const seen = new Set();
  for (const item of cases) {
    const relativePath = `${scope}/cases/${item.name}`;
    if (item.key !== null && seen.has(item.key)) reportIssue(`Duplicate case ID ${canonicalId(item.key)} in ${scope}`, 'duplicate_case_id');
    if (!indexIds.has(item.key)) reportIssue(`Orphan case file ${relativePath}`, 'orphan_case');
    seen.add(item.key);

    const content = reportOrThrow(() => readStoreFile(item.filePath), reportIssue);
    if (content === null) continue;
    const lines = splitLines(content);
    if (lines.length > 20) reportIssue(`${relativePath} exceeds 20 lines (${lines.length})`, 'case_too_long');
    checkRedaction(relativePath, lines, reportIssue);
  }
}

function gatherDoctor({ extraPaths }) {
  const distinct = new Map();
  const reportIssue = (message, type = 'store_error') => {
    if (!distinct.has(message)) distinct.set(message, { type, message });
  };
  let safeRoot = true;
  reportOrThrow(() => checkedStoreEntry(MEMORY_ROOT, true), error => {
    safeRoot = false;
    reportIssue(error);
  });
  if (safeRoot) {
    for (const [relativePath, directory] of [['README.md', false], ['MEMORY_PROTOCOL.md', false],
      ['_global/index.md', false], ['_global/cases', true]]) {
      reportOrThrow(() => {
        if (!checkedStoreEntry(path.join(MEMORY_ROOT, relativePath), directory)) reportIssue(`Missing ${relativePath}`, 'missing_store_entry');
      }, reportIssue);
    }
    reportOrThrow(() => {
      const globalPath = path.dirname(PROMOTION_LOCK);
      if (checkedStoreEntry(globalPath, true) && entry(PROMOTION_LOCK)) reportIssue('Promotion lock exists in _global', 'promotion_lock');
    }, reportIssue);
    for (const scope of findScopes(null, reportIssue)) checkScope(scope, reportIssue);
    const targets = reportOrThrow(() => hookTargets(extraPaths, reportIssue), reportIssue) ?? [];
    for (const [resolved, original] of targets) {
      reportOrThrow(() => {
        const content = readHookFile(resolved, original);
        if (content !== null && malformedHooks(content)) reportIssue(`Malformed hook markers in ${original}`, 'malformed_hook');
      }, reportIssue);
    }
  }
  const issues = [...distinct.values()];
  return { storePath: MEMORY_ROOT, ok: issues.length === 0, issueCount: issues.length, issues };
}

function printDoctor({ ok, issueCount, issues }) {
  for (const { message } of issues) console.log(`Issue: ${message}`);
  console.log(ok ? 'No issues found.' : `Doctor found ${issueCount} issue(s).`);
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
  return freeCaseId(occupied, randomInt(0x10000), GLOBAL_SCOPE);
}

function freeCaseId(occupied, start, scope) {
  for (let offset = 0; offset < 0x10000; offset += 1) {
    const candidate = `E-${((start + offset) % 0x10000).toString(16).padStart(4, '0')}`;
    if (!occupied.has(candidate.toLowerCase())) return candidate;
  }
  throw new Error(`No free case ID in ${scope}.`);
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

function withStoreLock(action) {
  try {
    fs.mkdirSync(PROMOTION_LOCK);
  } catch (error) {
    if (error.code !== 'EEXIST') throw error;
    throw new Error('Promotion lock exists. Run agent-memory doctor before retrying.', { cause: error });
  }
  const lock = checkedStoreEntry(PROMOTION_LOCK, true);
  if (!lock) throw new Error(STORE_CHANGED);
  try {
    return action();
  } finally {
    updateFileEntry(() => {
      const current = checkedStoreEntry(PROMOTION_LOCK, true);
      if (current?.dev === lock.dev && current.ino === lock.ino) fs.rmdirSync(PROMOTION_LOCK);
    });
  }
}

function promote({ operands: [scope, rawId] }) {
  const id = canonicalId(rawId);
  preparePromotion(scope, id);
  const destinationId = withStoreLock(() => {
    const plan = preparePromotion(scope, id);
    const chosen = choosePromotionId(id, plan.global);
    performPromotion(scope, id, chosen, plan);
    return chosen;
  });
  if (id !== destinationId) console.log(`Remapped ID ${id} to ${destinationId}.`);
  console.log(`Promoted ${scope}/${id} to ${GLOBAL_SCOPE}/${destinationId}.`);
}

function requireStore() {
  if (!checkedStoreEntry(MEMORY_ROOT, true)) throw new Error('Memory store missing. Run agent-memory init.');
}

function checkBackupTree() {
  requireStore();
  const pending = [MEMORY_ROOT];
  while (pending.length) {
    const directory = pending.pop();
    for (const name of fs.readdirSync(directory)) {
      const target = path.join(directory, name);
      const info = storeEntry(target);
      if (info?.isDirectory()) pending.push(target);
      else if (!info?.isFile()) throw new Error('Unsafe entry in memory store.');
    }
  }
}

function backup({ init, message = 'backup: agent-memory snapshot', noCommit }) {
  checkBackupTree();
  // Pin Git to this store even inside another repository or a Git hook.
  const env = { ...process.env };
  for (const key of Object.keys(env)) {
    if (/^GIT_(DIR|COMMON_DIR|WORK_TREE|INDEX_FILE|OBJECT_DIRECTORY|ALTERNATE_OBJECT_DIRECTORIES|PREFIX|QUARANTINE_PATH)$/i.test(key)) {
      delete env[key];
    }
  }
  env.GIT_DIR = path.join(MEMORY_ROOT, '.git');
  env.GIT_WORK_TREE = MEMORY_ROOT;
  function git(...args) {
    const result = spawnSync('git', args, { cwd: MEMORY_ROOT, env, windowsHide: true, stdio: 'ignore' });
    if (result.error) throw new Error('Git unavailable. Install git and check PATH.');
    if (result.status === 0 || (args[0] === 'diff' && result.status === 1)) return result.status;
    const hint = args[0] === 'commit' ? ' Check Git author identity and commit settings.' : '';
    throw new Error(`Git ${args[0]} failed.${hint}`);
  }
  git('--version');
  if (!checkedStoreEntry(env.GIT_DIR, true)) {
    if (!init) throw new Error('No backup repository. Pass --init to initialize Git in the memory store.');
    git('init');
  }
  if (init) {
    atomicWrite(path.join(MEMORY_ROOT, '.gitignore'), '*.lock\n.promote.lock/\n*.tmp\n*.tmp.*\n',
      { store: true, createOnly: true });
  }
  git('add', '-A');
  if (!git('diff', '--cached', '--quiet')) console.log('Nothing to back up.');
  else if (noCommit) console.log('Backup staged.');
  else {
    git('commit', '-m', message);
    console.log('Backup committed.');
  }
}

const PLAYBOOK_FORMAT = 'agent-memory-playbook';
const INVALID_BUNDLE = 'Invalid or unsafe playbook. Check format, scopes, case IDs, filenames and content (1 MiB maximum per case).';

function safeWindowsPlaybookEntry(file, exists) {
  // Node's lstat recognizes symlinks and junctions but omits other reparse tags.
  const systemRoot = process.env.SystemRoot;
  if (!systemRoot || !path.isAbsolute(systemRoot)) return false;
  const powershell = path.join(systemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  const result = spawnSync(powershell, ['-NoProfile', '-NonInteractive', '-Command', `
    try {
      $attributes = [IO.File]::GetAttributes($env:AGENT_MEMORY_PLAYBOOK_ENTRY)
      if ($attributes -band [IO.FileAttributes]::ReparsePoint) { exit 1 }
      exit 0
    } catch [IO.FileNotFoundException] { exit 2 }
      catch { exit 1 }
  `], {
    env: { ...process.env, AGENT_MEMORY_PLAYBOOK_ENTRY: path.toNamespacedPath(file) },
    windowsHide: true,
    stdio: 'ignore',
  });
  return result.status === (exists ? 0 : 2);
}

function playbookPath(raw, output = false) {
  const file = path.resolve(expandHome(raw));
  const unsafe = new Error('Unsafe or inaccessible playbook path.');
  if (isWithin(MEMORY_ROOT, file) || path.dirname(file) === file) throw unsafe;
  try {
    // Resolve ancestors first and keep the leaf intact for the no-follow check.
    const parent = fs.realpathSync.native(path.dirname(file));
    if (!entry(parent)?.isDirectory()) throw unsafe;
    const target = path.join(parent, path.basename(file));
    const resolvedRoot = resolveTarget(MEMORY_ROOT);
    const rootEntry = entry(resolvedRoot);
    if (resolvesInsideStore(resolvedRoot, rootEntry, parent)) throw unsafe;
    const info = entry(target);
    if (info ? !info.isFile() : !output) throw unsafe;
    if (process.platform === 'win32' && !safeWindowsPlaybookEntry(target, Boolean(info))) throw unsafe;
    return target;
  } catch {
    throw unsafe;
  }
}

function exactKeys(value, keys) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
}

function validatePlaybook(bundle, remapScope) {
  const invalid = new Error(INVALID_BUNDLE);
  if (!exactKeys(bundle, ['format', 'version', 'exportedAt', 'scopes'])
      || bundle.format !== PLAYBOOK_FORMAT || bundle.version !== 1 || !Array.isArray(bundle.scopes)
      || typeof bundle.exportedAt !== 'string'
      || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)$/.test(bundle.exportedAt)
      || bundle.exportedAt.startsWith('0000-') || !Number.isFinite(Date.parse(bundle.exportedAt))
      || new Date(bundle.exportedAt).toISOString().slice(0, 19) !== bundle.exportedAt.slice(0, 19)) throw invalid;
  const scopes = new Set();
  for (const group of bundle.scopes) {
    if (!exactKeys(group, ['scope', 'cases']) || typeof group.scope !== 'string' || !validScope(group.scope)
        || scopes.has(group.scope) || !Array.isArray(group.cases)) throw invalid;
    scopes.add(group.scope);
    const ids = new Set();
    for (const item of group.cases) {
      if (!exactKeys(item, ['id', 'filename', 'indexRow', 'content'])
          || Object.values(item).some(value => typeof value !== 'string' || /[\0\uD800-\uDFFF]/u.test(value))) throw invalid;
      const { id, filename, indexRow, content } = item;
      const key = id.toLowerCase();
      if (!CASE_ID.test(id) || ids.has(key) || !filename.endsWith('.md') || filename.includes('..') || filename.includes('.tmp.')
          || /[<>:"/\\|?*\x00-\x1f]/.test(filename) || Buffer.byteLength(filename) > 255
          || CASE_FILENAME.exec(filename)?.[1].toLowerCase() !== key
          || /[\r\n\uFEFF]/.test(indexRow) || parseIndex(indexRow).rows[0]?.id !== key
          || !trimWhitespace(content) || Buffer.byteLength(content) > 1024 * 1024) throw invalid;
      ids.add(key);
      const heading = /^#[ \t]+(E(?:-[0-9a-f]{4}|[0-9]{3}))[ \t]*:/im.exec(content.replace(/^\uFEFF/, ''));
      if (heading && heading[1].toLowerCase() !== key) throw invalid;
      for (const match of content.matchAll(/^- Scope:[ \t]*([^\r\n]*)/gm)) {
        const declared = trimWhitespace(match[1]);
        if (!validScope(declared) || (declared !== group.scope && declared !== remapScope)) throw invalid;
      }
    }
  }
}

function exportPlaybook({ out, scope }) {
  requireStore();
  const names = findScopes(scope);
  if (scope && !names.length) throw new Error('Requested scope does not exist.');
  const scopes = names.map(name => {
    const { index, cases } = readScope(name);
    const permanent = cases.filter(item => !item.name.includes('.tmp.'));
    const files = new Map(permanent.map(item => [item.key, item]));
    const records = index.rows.map(row => {
      const item = files.get(row.id);
      if (!item) throw new Error('Missing or ambiguous case. Run agent-memory doctor.');
      files.delete(row.id);
      return {
        id: row.fields[0], filename: item.name, indexRow: index.lines[row.position].replace(/\r?\n$/, ''),
        content: readStoreFile(item.filePath),
      };
    });
    if (files.size || records.length !== permanent.length) {
      throw new Error('Unindexed or ambiguous case. Run agent-memory doctor.');
    }
    return { scope: name, cases: records };
  });
  const bundle = { format: PLAYBOOK_FORMAT, version: 1, exportedAt: new Date().toISOString(), scopes };
  validatePlaybook(bundle);
  atomicWrite(playbookPath(out, true), JSON.stringify(bundle, null, 2) + '\n');
  console.log(`Exported ${scopes.reduce((count, group) => count + group.cases.length, 0)} case(s).`);
}

function normalizedCase(content) {
  return content.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n');
}

function rewriteCase(item, id, scope) {
  const suffix = item.filename.slice(item.id.length);
  let content = item.content.replace(/^(- Scope:[ \t]*)[^\r\n]*?([ \t]*)$/gm,
    (line, prefix, trailing) => prefix + scope + trailing);
  if (id !== item.id) {
    const bom = content.startsWith('\uFEFF') ? '\uFEFF' : '';
    const body = content.slice(bom.length);
    const heading = new RegExp(`^(#[ \\t]+)${item.id}(?=[ \\t]*:)`, 'im');
    content = bom + (heading.test(body) ? body.replace(heading, `$1${id}`)
      : `# ${id}: ${suffix.slice(1, -3)}${preferredEnding(splitLines(body))}${body}`);
  }
  return { filename: id === item.id ? item.filename : id + suffix, content };
}

function planImport(bundle, scope) {
  const groups = new Map([[GLOBAL_SCOPE, []]]);
  for (const group of bundle.scopes) {
    const destination = scope ?? group.scope;
    if (!groups.has(destination)) groups.set(destination, []);
    for (const item of group.cases) groups.get(destination).push(item);
  }
  const actions = [];
  const writes = [];
  const directories = [];
  for (const name of ['README.md', 'MEMORY_PROTOCOL.md']) {
    const file = path.join(MEMORY_ROOT, name);
    if (!checkedStoreEntry(file)) writes.push({ file, before: null, after: readTemplate(name) + '\n' });
  }
  for (const [name, items] of groups) {
    const { indexPath, indexText, index, casesPath, cases } = readScope(name);
    directories.push(path.dirname(indexPath), casesPath);
    const existing = new Map();
    const occupied = new Set(index.rows.map(row => row.id));
    for (const file of cases) {
      if (file.key === null) continue;
      if (existing.has(file.key)) throw new Error('Ambiguous destination. Run agent-memory doctor.');
      existing.set(file.key, { filename: file.name, content: readStoreFile(file.filePath) });
      occupied.add(file.key);
    }
    const reserved = new Set([...occupied, ...items.map(item => item.id.toLowerCase())]);
    let next = 0;
    const rows = [];
    for (const item of items) {
      const key = item.id.toLowerCase();
      const original = rewriteCase(item, item.id, name);
      const current = existing.get(key);
      let id = item.id;
      let record = original;
      if (current && normalizedCase(current.content) === normalizedCase(original.content)) {
        actions.push(`skip ${name}/${id}`);
        continue;
      }
      if (occupied.has(key)) {
        // Probe in the same order in both runtimes, recognizing an earlier remap on retry.
        const suffix = item.filename.slice(item.id.length);
        const previous = [...existing].some(([previousKey, file]) => {
          if (previousKey === key || !previousKey.startsWith('e-') || file.filename.slice(6) !== suffix) return false;
          const rewritten = rewriteCase(item, canonicalId(previousKey), name);
          return normalizedCase(file.content) === normalizedCase(rewritten.content);
        });
        if (previous) {
          actions.push(`skip ${name}/${item.id}`);
          continue;
        }
        id = freeCaseId(reserved, next, name);
        reserved.add(id.toLowerCase());
        next = Number.parseInt(id.slice(2), 16) + 1;
        record = rewriteCase(item, id, name);
        actions.push(`remap ${name}/${item.id} -> ${id}`);
      } else {
        actions.push(`add ${name}/${id}`);
      }
      occupied.add(id.toLowerCase());
      existing.set(id.toLowerCase(), record);
      const file = path.join(casesPath, record.filename);
      writes.push({ file, before: null, after: record.content });
      rows.push(id === item.id ? item.indexRow : item.indexRow.replace(new RegExp(item.id, 'i'), id));
    }
    if (rows.length || indexText === null) {
      const base = indexText ?? (name === GLOBAL_SCOPE ? INDEX_HEADER : '# Error Index\n');
      const ending = preferredEnding(index.lines);
      const separator = rows.length && base.replace(/^\uFEFF/, '') && !base.endsWith('\n') ? ending : '';
      const after = base + separator + rows.map(row => row + ending).join('');
      writes.push({ file: indexPath, before: indexText, after });
    }
  }
  return { actions, directories, writes };
}

function applyImport(bundle, scope) {
  const created = [];
  function ensureDirectory(directory) {
    if (checkedStoreEntry(directory, true)) return;
    try {
      fs.mkdirSync(directory);
      created.push(directory);
    } catch (error) {
      if (error.code !== 'EEXIST' || !checkedStoreEntry(directory, true)) throw error;
    }
  }
  try {
    ensureDirectory(MEMORY_ROOT);
    ensureDirectory(path.dirname(PROMOTION_LOCK));
    return withStoreLock(() => {
      const plan = planImport(bundle, scope);
      const applied = [];
      try {
        for (const directory of plan.directories) ensureDirectory(directory);
        for (const change of plan.writes) {
          const { file, before, after } = change;
          requireStoreContent(file, before);
          if (!atomicWrite(file, after, { store: true, createOnly: before === null })) throw new Error(STORE_CHANGED);
          applied.push(change);
        }
      } catch (error) {
        let incomplete = false;
        for (const { file, before, after } of applied.reverse()) {
          try {
            if (before === null) removeStoreFile(file, after);
            else {
              requireStoreContent(file, after);
              atomicWrite(file, before, { store: true });
            }
          } catch {
            incomplete = true;
          }
        }
        const recovery = incomplete ? ' Recovery incomplete. Run agent-memory doctor.' : ' Changes rolled back.';
        throw new Error('Import failed.' + recovery, { cause: error });
      }
      return plan.actions;
    });
  } catch (error) {
    for (const directory of created.reverse()) {
      try {
        if (checkedStoreEntry(directory, true)) fs.rmdirSync(directory);
      } catch {
        // A concurrent writer may now own files here. Never remove a non-empty directory.
      }
    }
    throw error;
  }
}

function importPlaybook({ operands: [raw], scope, dryRun }) {
  const file = playbookPath(raw);
  let bundle;
  try {
    bundle = JSON.parse(readUtf8(file, 'playbook'));
  } catch {
    throw new Error(INVALID_BUNDLE);
  }
  validatePlaybook(bundle, scope);
  const actions = dryRun ? planImport(bundle, scope).actions : applyImport(bundle, scope);
  if (dryRun) for (const action of actions) console.log(action);
  const count = verb => actions.filter(action => action.startsWith(verb)).length;
  console.log(`${dryRun ? 'Dry run' : 'Imported'}: added=${count('add')} remapped=${count('remap')} skipped=${count('skip')}`);
}

function printHelp() {
  console.log(`Usage:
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

Optional hook targets: ~/.agent-memory/config.json (extraPaths array).`);
}

function printResult({ json }, result, renderText) {
  if (json) console.log(JSON.stringify(result, null, 2));
  else renderText(result);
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
      printResult(options, gatherStatus(options), printStatus);
      break;
    case 'list':
      printResult(options, gatherList(options), printList);
      break;
    case 'search':
      printResult(options, gatherSearch(options), printSearch);
      break;
    case 'doctor': {
      const result = gatherDoctor(options);
      printResult(options, result, printDoctor);
      return result.ok ? 0 : 1;
    }
    case 'backup':
      backup(options);
      break;
    case 'export':
      exportPlaybook(options);
      break;
    case 'import':
      importPlaybook(options);
      break;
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
  let message = error.message;
  if (['backup', 'export', 'import'].includes(process.argv[2])) {
    if (message.startsWith('Refusing symlink or junction')) message = 'Refusing symlink or junction in memory store.';
    else if (message.startsWith('Expected a ')) message = 'Unsafe entry in memory store.';
    else if (error.code) message = 'Cannot access memory store or playbook file.';
  }
  console.error(`agent-memory: ${message}`);
  process.exitCode = 1;
}
