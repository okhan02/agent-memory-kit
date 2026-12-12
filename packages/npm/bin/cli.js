#!/usr/bin/env node
import { randomUUID } from 'node:crypto';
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
  const [firstArg = 'help', ...rest] = argv;
  let command = HELP_FLAGS.has(firstArg) ? 'help' : firstArg;
  const extraPaths = [];
  let purgeMemory = false;
  let createMissingParents = false;

  for (let i = 0; i < rest.length; i += 1) {
    const arg = rest[i];
    if (arg === '--path' && rest[i + 1]) {
      extraPaths.push(path.resolve(expandHome(rest[i + 1])));
      i += 1;
    } else if (HELP_FLAGS.has(arg)) {
      command = 'help';
    } else if (arg === '--purge') {
      purgeMemory = true;
    } else if (arg === '--create-dirs') {
      createMissingParents = true;
    }
  }

  return { command, extraPaths, purgeMemory, createMissingParents };
}

function entry(filePath) {
  return fs.lstatSync(filePath, { bigint: true, throwIfNoEntry: false });
}

function storeEntry(filePath) {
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

function hookTargets(extraPaths) {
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
    '# Global Error Index\n# Format: ID | Tool/Code | Keywords | Short Symptom'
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

function showStatus({ extraPaths }) {
  const targets = [...new Set([...DEFAULT_TARGETS, ...extraPaths])];
  console.log(`Memory store exists: ${fs.existsSync(MEMORY_ROOT)} (${MEMORY_ROOT})`);
  for (const filePath of targets) {
    if (!fs.existsSync(filePath)) continue;
    const content = fs.readFileSync(filePath, 'utf8');
    const hasHook = stripHook(content) !== content;
    console.log(`[${hasHook ? 'HOOKED' : 'PLAIN '}] ${filePath}`);
  }
}

function printHelp() {
  console.log(`Usage:
  agent-memory init
  agent-memory sync [--path <config-file>] [--create-dirs]
  agent-memory status [--path <config-file>]
  agent-memory uninstall [--path <config-file>] [--purge]
  agent-memory help | --help | -h`);
}

const options = parseArgs(process.argv.slice(2));

try {
  run(options);
} catch (error) {
  console.error(`agent-memory: ${error.message}`);
  process.exitCode = 1;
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
    case 'uninstall':
      uninstallHooks(options);
      break;
    default:
      printHelp();
      process.exitCode = options.command === 'help' ? 0 : 1;
  }
}
