'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { createTasksService } = require('../lib/tasks-service');

test('edição exige revisão e passa pela CLI sem registrar horas', async () => {
  const calls = [];
  const tasks = createTasksService({ python: 'python', scriptsDir: '/trusted', configFile: '/config', run: async (_, args) => {
    calls.push(args);
    return { stdout: '{}' };
  } });
  await assert.rejects(tasks.edit('@1', 'proximo-passo', 'próximo', ''), /Revisão/);
  await tasks.edit('@1', 'proximo-passo', 'próximo', 'rev-1');
  assert.deepEqual(calls[0].slice(-5), ['@1', '--proximo-passo', 'próximo', '--revision', 'rev-1']);
  assert.equal(calls[0].includes('log'), false);
  await assert.rejects(tasks.edit('@1', 'descricao', 'x', 'rev-1'), /não permitido/);
});

test('criação valida campos, recusa modelo intacto e repassa o erro da CLI', async () => {
  const calls = [];
  let fail = false;
  const tasks = createTasksService({ python: 'python', scriptsDir: '/trusted', configFile: '/config', run: async (_, args) => {
    calls.push(args);
    if (fail) throw Object.assign(new Error('Command failed'), { stdout: '{"error": "descricao: fora do contrato"}' });
    return { stdout: '{"id": "t-1", "revision": "r1"}' };
  } });
  const base = { tipo: 'tarefa', titulo: ' Nova ', size: 2, descricao: '## Resumo rápido\n- **Tarefa** — x', modelo: 'modelo' };
  await assert.rejects(tasks.create({ ...base, tipo: 'pergunta' }), /Tipo/);
  await assert.rejects(tasks.create({ ...base, size: 7 }), /Size/);
  await assert.rejects(tasks.create({ ...base, descricao: ' modelo ' }), /exemplos/);
  assert.equal(calls.length, 0);
  assert.deepEqual(await tasks.create(base), { id: 't-1', revision: 'r1' });
  assert.deepEqual(calls[0].slice(-9), ['add', '--tipo', 'tarefa', '--titulo', 'Nova', '--size', '2', '--descricao', base.descricao]);
  fail = true;
  await assert.rejects(tasks.create(base), /fora do contrato/);
});

test('resolve os scripts a cada chamada', async () => {
  let current = '/plugins/a';
  const used = [];
  const tasks = createTasksService({ python: 'python', scriptsDir: () => current, configFile: '/config', run: async (_, args) => {
    used.push(args[2]);
    return { stdout: '{}' };
  } });
  await tasks.cli('show', '@1');
  current = '/plugins/b';
  await tasks.cli('show', '@1');
  assert.match(used[0], /plugins.a/);
  assert.match(used[1], /plugins.b/);
});
