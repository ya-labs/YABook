'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { SyncTree } = require('../lib/sync-tree');

test('painel apresenta componentes e registra apenas metadados no histórico', async () => {
  class Emitter { constructor() { this.event = () => {}; } fire() {} }
  class TreeItem { constructor(label) { this.label = label; } }
  const vscode = { EventEmitter: Emitter, TreeItem, ThemeIcon: class {}, TreeItemCollapsibleState: { None: 0, Collapsed: 1 } };
  let saved;
  const storage = { get: (_, fallback) => fallback, update: async (_, value) => { saved = value; } };
  const entry = { status: 'erro', checkedAt: '2026-01-01T00:00:00Z', error: 'conteúdo privado' };
  const tree = new SyncTree(vscode, () => ({ memoria: entry }), storage);
  tree.observe({ memoria: entry });
  await tree.saving;
  const items = tree.getChildren();
  assert.equal(items.length, 5);
  assert.equal(items[2].command.arguments[0], 'memoria');
  assert.equal(tree.getChildren(items[4]).length, 1);
  assert.equal(JSON.stringify(saved).includes('conteúdo privado'), false);
  tree.observe({ memoria: entry });
  assert.equal(tree.history.length, 1);
});
