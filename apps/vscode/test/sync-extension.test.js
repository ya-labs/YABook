'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const Module = require('node:module');
const os = require('node:os');
const path = require('node:path');
const sync = require('../lib/sync');

test('atalho aguarda sincronização e exige escolha explícita para operar offline', async () => {
  let finish;
  const pending = new Promise((resolve) => { finish = resolve; });
  const commands = new Map();
  const opened = [];
  const executed = [];
  let links;
  let choice;
  const disposable = () => ({ dispose() {} });
  const watcher = () => ({ ...disposable(), onDidCreate: disposable, onDidChange: disposable, onDidDelete: disposable });
  class Emitter { constructor() { this.event = () => {}; } fire() {} dispose() {} }
  const settings = { get: (name) => ({ syncAutomatico: true, syncIntervaloMinutos: 15, syncScriptsDir: '', python: 'python' }[name]) };
  const vscode = {
    EventEmitter: Emitter, RelativePattern: class {}, StatusBarAlignment: { Left: 1 },
    Uri: { file: (p) => ({ fsPath: p }), parse: (p) => p },
    workspace: { getConfiguration: () => settings, createFileSystemWatcher: watcher,
      registerTextDocumentContentProvider: disposable, workspaceFolders: [] },
    window: { createStatusBarItem: () => ({ ...disposable(), show() {} }),
      registerTreeDataProvider: disposable, registerWebviewViewProvider: disposable, createTreeView: () => ({ ...disposable(), badge: undefined }), registerUriHandler: (handler) => { links = handler; return disposable(); },
      showWarningMessage: async () => choice },
    commands: { executeCommand: async (...args) => { executed.push(args); }, registerCommand: (name, fn) => { commands.set(name, fn); return disposable(); } },
    comments: { createCommentController: disposable },
    env: { openExternal: async (url) => opened.push(url) },
  };
  const original = Module._load;
  Module._load = function(request, parent, ...rest) {
    if (request === 'vscode') return vscode;
    if (parent?.filename.endsWith('extension.js') && request === './lib/sync') {
      return { ...sync, createServices: () => ({}), createCoordinator: () => ({ sync: () => pending, snapshot: () => ({}), wait: (name) => pending.then((state) => state[name]) }) };
    }
    if (parent?.filename.endsWith('extension.js') && request === './lib/yabook') {
      return { findSyncScripts: () => '/trusted', memoryRoot: () => '/memory', tasksPort: () => 8765, serving: async () => true };
    }
    return original.call(this, request, parent, ...rest);
  };
  let extension;
  try { extension = require('../extension'); } finally { Module._load = original; }
  const context = { subscriptions: [], globalState: { get: (_, fallback) => fallback, update: async () => {} } };
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'yabook-link-'));
  const config = process.env.CLAUDE_CONFIG_DIR;
  process.env.CLAUDE_CONFIG_DIR = home;
  try {
    extension.activate(context);
    const open = commands.get('yabook.memoria.mapa')();
    const openTasks = commands.get('yabook.tasks.site')();
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(opened.length, 0);
    finish({ memoria: { status: 'erro' }, tasks: { status: 'sincronizada' } });
    await open;
    await openTasks;
    assert.equal(opened.length, 1);
    choice = 'Continuar offline';
    await commands.get('yabook.memoria.mapa')();
    assert.equal(opened.length, 2);
    const id = 'cd40391b-cd53-4398-b6f7-0d21f4e7eb4a';
    fs.mkdirSync(path.join(home, 'projects', 'p'), { recursive: true });
    fs.writeFileSync(path.join(home, 'projects', 'p', `${id}.jsonl`), '{}\n');
    executed.length = 0;
    await links.handleUri({ path: '/conversa', query: 'id=../../outra' });
    assert.deepEqual(executed, []);
    await links.handleUri({ path: '/conversa', query: `id=${id}` });
    assert.deepEqual(executed, [['claude-vscode.editor.open', id, undefined, undefined, undefined, undefined,
      { programmatic: 'honor-preferred-location' }]]);
  } finally {
    if (config === undefined) delete process.env.CLAUDE_CONFIG_DIR; else process.env.CLAUDE_CONFIG_DIR = config;
    fs.rmSync(home, { recursive: true, force: true });
    for (const item of context.subscriptions) item?.dispose?.();
  }
});
