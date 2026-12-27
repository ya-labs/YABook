'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { createCoordinator, createServices, memoryStatus, guardInitial, isSynchronized } = require('../lib/sync');

test('bloqueia a entrada até sincronizar ou escolher explicitamente offline', async () => {
  const initial = Promise.resolve({ memoria: { status: 'erro' }, tasks: { status: 'sincronizada' } });
  assert.deepEqual(await guardInitial({ initial, decide: async () => 'cancel' }), { allowed: false, offline: false });
  assert.deepEqual(await guardInitial({ initial, decide: async () => 'offline' }), { allowed: true, offline: true });
  assert.deepEqual(await guardInitial({ initial, decide: async () => 'retry', retry: async () => ({ memoria: { status: 'sincronizada' } }) }),
    { allowed: true, offline: false });
  assert.deepEqual(await guardInitial({ initial, decide: async () => 'retry' }), { allowed: false, offline: false });
});

test('versão local mais recente é um resultado válido da verificação', async () => {
  const services = createServices({ updateExtension: async () => ({ status: 'versao_local_mais_recente' }) });
  const extensao = await services.extensao();
  assert.equal(extensao.status, 'versao_local_mais_recente');
  assert.equal(isSynchronized({ extensao }), true);
});

test('memória com conflitos ou curadoria não é tratada como sincronizada', () => {
  assert.equal(memoryStatus({ own: { status: 'conflict' } }), 'revisao');
  assert.equal(memoryStatus({ status: 'refused', own: { status: 'refused' }, sources: [] }), 'revisao');
  assert.equal(memoryStatus({ publication: { status: 'refused' } }), 'revisao');
  assert.equal(memoryStatus({ curation: { candidates: [{}] } }), 'revisao');
  assert.equal(memoryStatus({ publication: { status: 'pending_push' } }), 'revisao');
  assert.equal(memoryStatus({ publication: { status: 'pending_commit' } }), 'revisao');
  assert.equal(memoryStatus({ own: { status: 'offline' } }), 'revisao');
  assert.equal(memoryStatus({ sources: [{ status: 'offline_or_invalid' }] }), 'revisao');
  assert.equal(memoryStatus({ own: { status: 'updated' }, curation: { candidates: [] } }), 'sincronizada');
});

test('serviços usam CLI existente, UTF-8 e reportam pendências', async () => {
  const calls = [];
  const execute = async (...args) => {
    calls.push(args);
    return { stdout: JSON.stringify({ curation: { candidates: [{}] } }) };
  };
  const services = createServices({ python: 'python', scriptsDir: '/scripts', memoryRoot: '/memory', configFile: '/config', execute });
  assert.equal((await services.memoria()).status, 'revisao');
  assert.equal((await services.tasks()).status, 'sincronizada');
  assert.deepEqual(calls[0][1].slice(0, 2), ['-X', 'utf8']);
  assert.ok(calls[1][1].includes('/config'));
});

test('atualização do plugin sinaliza reinício e pendências', async () => {
  let output = { components: { codex: { status: 'updated', restart_required: true } } };
  const execute = async () => ({ stdout: JSON.stringify(output) });
  const services = createServices({ python: 'python', scriptsDir: '/scripts', memoryRoot: '/memory', configFile: '/config', updatePlugin: true, execute });
  const updated = await services.plugin();
  assert.equal(updated.status, 'sincronizada');
  assert.equal(updated.restartRequired, true);
  output = { components: { claude: { status: 'updated', registration: 'pending: indisponível' } } };
  assert.equal((await services.plugin()).status, 'revisao');
  output = { components: { codex: { status: 'synchronized' }, claude: { status: 'blocked', reason: 'Pasta do plugin em uso' } } };
  const blocked = await services.plugin();
  assert.equal(blocked.status, 'revisao');
  assert.equal(blocked.detail.reason, 'Pasta do plugin em uso');
  assert.equal(blocked.restartRequired, false);
});

test('memória com arquivos locais pendentes não é considerada sincronizada', async () => {
  const execute = async (program) => program === 'git' ? { stdout: ' M records/R1.json\n' } :
    { stdout: JSON.stringify({ own: { status: 'up_to_date', ahead: 0 }, curation: { candidates: [] } }) };
  const services = createServices({ python: 'python', scriptsDir: '/scripts', memoryRoot: '/memory', configFile: '/config', execute });
  const result = await services.memoria();
  assert.equal(result.status, 'revisao');
  assert.equal(result.detail.localChanges, 1);
});

test('executa componentes e preserva falhas independentes', async () => {
  const calls = [];
  const sync = createCoordinator({
    memoria: async () => { calls.push('memoria'); throw new Error('sem rede'); },
    tasks: async () => { calls.push('tasks'); return { status: 'sincronizada' }; },
  });
  const result = await sync.sync();
  assert.deepEqual(calls, ['memoria', 'tasks']);
  assert.equal(result.memoria.status, 'erro');
  assert.equal(result.tasks.status, 'sincronizada');
});

test('reutiliza execução em andamento sem sincronizações simultâneas', async () => {
  let finish;
  let calls = 0;
  const sync = createCoordinator({ memoria: () => { calls++; return new Promise((resolve) => { finish = resolve; }); } });
  const first = sync.sync();
  const second = sync.sync();
  assert.equal(first, second);
  await Promise.resolve();
  finish({ status: 'sincronizada' });
  await first;
  assert.equal(calls, 1);
});

test('componente rápido não espera outro componente lento', async () => {
  let finish;
  const sync = createCoordinator({
    memoria: () => new Promise((resolve) => { finish = resolve; }),
    tasks: async () => ({ status: 'sincronizada' }),
  });
  const all = sync.sync();
  assert.equal((await sync.wait('tasks')).status, 'sincronizada');
  assert.equal(sync.snapshot().memoria.status, 'sincronizando');
  finish({ status: 'sincronizada' });
  await all;
});

test('componente solicitado durante outra sincronização é executado depois', async () => {
  let finish;
  const calls = [];
  const sync = createCoordinator({
    memoria: () => { calls.push('memoria'); return new Promise((resolve) => { finish = resolve; }); },
    tasks: async () => { calls.push('tasks'); return { status: 'sincronizada' }; },
  });
  const first = sync.sync(['memoria']);
  const second = sync.sync(['tasks']);
  await Promise.resolve();
  finish({ status: 'sincronizada' });
  await first;
  await second;
  assert.deepEqual(calls, ['memoria', 'tasks']);
});

test('localiza os scripts a cada execução quando o sync troca a pasta do pacote', async () => {
  const paths = [];
  let current = '/plugins/antigo';
  const execute = async (_, args) => {
    paths.push(args[2]);
    return { stdout: '{}' };
  };
  const services = createServices({ python: 'python', scriptsDir: () => current, configFile: '/config', execute });
  await services.tasks();
  current = '/plugins/novo';
  await services.tasks();
  assert.match(paths[0], /antigo/);
  assert.match(paths[1], /novo/);
  current = null;
  await assert.rejects(services.tasks(), /Scripts do YABook não encontrados/);
});

test('falha registra motivo do stderr sem URLs, credenciais nem caminhos locais', async () => {
  const { failureReason } = require('../lib/sync');
  const stderr = 'Traceback (most recent call last):\n  File "C:\\Users\\pessoa\\x.py"\n'
    + "FileNotFoundError: [WinError 3] caminho: 'C:\\Users\\pessoa\\AppData\\Local\\Temp\\yabook-remote-1\\source\\kilo' via https://api.github.com/x ghp_abc123\n";
  const reason = failureReason(stderr);
  assert.match(reason, /^FileNotFoundError/);
  assert.match(reason, /<…>\/kilo/);
  assert.doesNotMatch(reason, /pessoa|https?:|ghp_abc/);
  const sync = createCoordinator({ plugin: async () => { throw Object.assign(new Error('x'), { stdout: '', stderr }); } });
  const result = await sync.sync();
  assert.equal(result.plugin.error, 'indisponivel');
  assert.equal(result.plugin.reason, reason);
  assert.equal(failureReason(''), undefined);
});

test('conflito do Tasks mostra os arquivos envolvidos', async () => {
  const stdout = JSON.stringify({ error: 'x', codigo: 'conflito', arquivos: ['tarefas/issue-agenda.md'] });
  const sync = createCoordinator({ tasks: async () => { throw Object.assign(new Error('x'), { stdout, stderr: '' }); } });
  const { tasks } = await sync.sync();
  assert.equal(tasks.error, 'conflito');
  assert.equal(tasks.reason, 'Arquivos em conflito: tarefas/issue-agenda.md');
});
