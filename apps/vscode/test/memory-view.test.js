'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { createMemoryService, MemoryTree } = require('../lib/memory-view');

test('memória consulta serviços existentes e distingue mudanças e publicação', async () => {
  const calls = [];
  const service = createMemoryService({ python: 'python', scriptsDir: '/trusted', root: '/vault', run: async (program, args) => {
    calls.push([program, args]);
    if (program === 'python') return { stdout: JSON.stringify([{ kind: 'pending_proposal', id: 'P-1' }]) };
    return { stdout: args.includes('status') ? ' M item.json\n?? new.json\n' : '2\n' };
  } });
  assert.equal((await service.cli('review'))[0].id, 'P-1');
  assert.deepEqual(await service.localState(), { modificacoesLocais: 2, commitsNaoPublicados: 2 });
  assert.equal(calls[0][1].includes('review'), true);
  assert.equal(calls.some(([, args]) => args.includes('apply')), false);
});

test('upstream ausente não é confundido com publicação concluída', async () => {
  const service = createMemoryService({ root: '/vault', run: async (_, args) => {
    if (args.includes('rev-list')) throw new Error('no upstream');
    return { stdout: '' };
  } });
  assert.deepEqual(await service.localState(), { modificacoesLocais: 0, commitsNaoPublicados: null });
});

test('visão de memória apresenta ações explícitas de consulta', () => {
  const vscode = { EventEmitter: class { constructor() { this.event = () => {}; } },
    TreeItem: class { constructor(label) { this.label = label; } }, ThemeIcon: class {} };
  const tree = new MemoryTree(vscode);
  assert.deepEqual(tree.getChildren().map((item) => item.command.command),
    ['yabook.memoria.buscar', 'yabook.memoria.revisao', 'yabook.memoria.externas', 'yabook.memoria.historico', 'yabook.memoria.estado']);
});
