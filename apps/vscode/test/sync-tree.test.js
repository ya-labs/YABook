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
  assert.match(tree.repairPrompt("memoria"), /Memória/);
  assert.doesNotMatch(tree.repairPrompt("memoria"), /conteúdo privado/);
});

test('painel sinaliza modo offline e necessidade de recarga por componente', () => {
  class TreeItem { constructor(label) { this.label = label; } }
  const vscode = { EventEmitter: class { constructor() { this.event = () => {}; } fire() {} }, TreeItem, ThemeIcon: class {},
    TreeItemCollapsibleState: { None: 0, Collapsed: 1 } };
  const storage = { get: (_, fallback) => fallback, update: async () => {} };
  const tree = new SyncTree(vscode, () => ({
    extensao: { status: 'sincronizada', result: { detail: { reloadRequired: true } } },
    tasks: { status: 'erro', offline: true },
    plugin: { status: 'versao_local_mais_recente' },
  }), storage);
  const items = tree.getChildren();
  assert.equal(items[1].description, 'Atualizado · recarregar');
  assert.equal(items[3].description, 'Não foi possível sincronizar · offline');
  assert.equal(items[2].description, 'Não verificado');
  assert.equal(items[0].description, 'Versão local mais recente');
});

test('pedido de reparo inclui o motivo higienizado da falha', () => {
  class TreeItem { constructor(label) { this.label = label; } }
  const vscode = { EventEmitter: class { constructor() { this.event = () => {}; } fire() {} }, TreeItem, ThemeIcon: class {},
    TreeItemCollapsibleState: { None: 0, Collapsed: 1 } };
  const storage = { get: (_, fallback) => fallback, update: async () => {} };
  const tree = new SyncTree(vscode, () => ({ plugin: { status: 'erro', error: 'indisponivel', reason: 'FileNotFoundError: <…>/kilo' } }), storage);
  assert.match(tree.repairPrompt('plugin'), /Código: indisponivel\. Motivo: FileNotFoundError: <…>\/kilo/);
  assert.match(tree.getChildren()[0].tooltip, /FileNotFoundError/);
});
