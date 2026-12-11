#!/usr/bin/env node
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const TEMPLATES_DIR = path.resolve(__dirname, '../templates');
const HOME = os.homedir();
const MEMORY_ROOT = path.join(HOME, '.agent-memory');
const GLOBAL_CASES_DIR = path.join(MEMORY_ROOT, '_global', 'cases');

const START_MARKER = '<!-- AGENT-MEMORY:START -->';
const END_MARKER = '<!-- AGENT-MEMORY:END -->';
const HELP_FLAGS = new Set(['--help', '-h']);
const HOOK_REGEX = new RegExp(
  `\\s*${escapeRegExp(START_MARKER)}[\\s\\S]*?${escapeRegExp(END_MARKER)}\\s*`,
  'g'
);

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

function escapeRegExp(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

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

function writeIfMissing(filePath, content) {
  if (!fs.existsSync(filePath)) {
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
    fs.writeFileSync(filePath, content + '\n', 'utf8');
    console.log(`Created: ${filePath}`);
  } else {
    console.log(`Preserved existing: ${filePath}`);
  }
}

function initMemory() {
  fs.mkdirSync(GLOBAL_CASES_DIR, { recursive: true });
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
  initMemory();
  fs.writeFileSync(path.join(MEMORY_ROOT, 'README.md'), readTemplate('README.md') + '\n', 'utf8');
  fs.writeFileSync(path.join(MEMORY_ROOT, 'MEMORY_PROTOCOL.md'), readTemplate('MEMORY_PROTOCOL.md') + '\n', 'utf8');
  const hookBlock = readTemplate('hook-block.md');
  const targets = [...new Set([...DEFAULT_TARGETS, ...extraPaths])];

  for (const filePath of targets) {
    const parentDir = path.dirname(filePath);
    if (!fs.existsSync(parentDir)) {
      if (createMissingParents) {
        fs.mkdirSync(parentDir, { recursive: true });
      } else {
        continue;
      }
    }

    const existing = fs.existsSync(filePath)
      ? fs.readFileSync(filePath, 'utf8')
      : '';
    const cleaned = existing.replace(HOOK_REGEX, '\n\n').trim();
    const nextContent = cleaned
      ? `${hookBlock}\n\n${cleaned}\n`
      : `${hookBlock}\n`;

    fs.writeFileSync(filePath, nextContent, 'utf8');
    console.log(`Synced hook: ${filePath}`);
  }
}

function uninstallHooks({ extraPaths, purgeMemory }) {
  const targets = [...new Set([...DEFAULT_TARGETS, ...extraPaths])];

  for (const filePath of targets) {
    if (!fs.existsSync(filePath)) continue;
    const existing = fs.readFileSync(filePath, 'utf8');
    const cleaned = existing.replace(HOOK_REGEX, '\n\n').trim();
    if (cleaned !== existing.trim()) {
      fs.writeFileSync(filePath, cleaned ? `${cleaned}\n` : '', 'utf8');
      console.log(`Removed hook from: ${filePath}`);
    }
  }

  if (purgeMemory && fs.existsSync(MEMORY_ROOT)) {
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
    const hasHook = content.includes(START_MARKER) && content.includes(END_MARKER);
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
