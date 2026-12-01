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
