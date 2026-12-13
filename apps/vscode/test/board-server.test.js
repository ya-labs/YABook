'use strict';

const assert = require('node:assert/strict');
const http = require('node:http');
const { test } = require('node:test');
const { boardServing, listener, stopBoard } = require('../lib/board-server');

const board = {
  pid: 123,
  started: 'agora',
  command: '"C:\\Program Files\\Python\\python.exe" "C:\\plugin antigo\\yabook_tasks.py" board --serve --port 8765',
};

test('reinício em porta livre dispensa procurar ou encerrar processos', async () => {
  await stopBoard(8765, { occupied: async () => false, identify: () => assert.fail() });
});

test('reinício valida o quadro e consulta novamente o dono da porta antes de encerrar', async () => {
  const checks = [];
  let running = true;
  await stopBoard(8765, {
    occupied: async () => running,
    identify: async () => { checks.push('processo'); return board; },
    confirm: async () => { checks.push('rota'); return true; },
    terminate: (pid, signal) => {
      assert.equal(pid, board.pid);
      assert.equal(signal, 'SIGTERM');
      checks.push('encerrar');
      running = false;
    },
  });
  assert.deepEqual(checks, ['processo', 'rota', 'processo', 'encerrar']);
});

test('reinício preserva outro programa, mesmo se a porta responder', async () => {
  await assert.rejects(stopBoard(8765, {
    occupied: async () => true,
    identify: async () => ({ ...board, command: 'node outro-servidor.js' }),
    confirm: () => assert.fail(),
    terminate: () => assert.fail(),
  }), /não foi identificado/);
});

test('reinício preserva o processo quando o PID foi reutilizado', async () => {
  const owners = [board, { ...board, started: 'depois' }];
  await assert.rejects(stopBoard(8765, {
    occupied: async () => true,
    identify: async () => owners.shift(),
    confirm: async () => true,
    terminate: () => assert.fail(),
  }), /mudou durante/);
});

test('a sondagem identifica o estado do quadro e rejeita outra resposta HTTP 200', async (t) => {
  let state = { tarefas: [], colunas: [], revisao: 'hash' };
  const server = http.createServer((request, response) => {
    assert.equal(request.url, '/api/estado');
    response.end(JSON.stringify(state));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise((resolve) => server.close(resolve)));
  assert.equal(await boardServing(server.address().port), true);
  state = { status: 'ok' };
  assert.equal(await boardServing(server.address().port), false);
});

test('identificação que expira informa o tempo esgotado em vez da linha de comando', async () => {
  const timeout = Object.assign(new Error('Command failed: powershell.exe ...'), { killed: true, signal: 'SIGTERM' });
  await assert.rejects(listener(8765, async (file, args, options) => {
    assert.ok(options.timeout >= 20000);
    throw timeout;
  }), /porta 8765 excedeu 20 s/);
});

test('identificação preserva outros erros do comando', async () => {
  const failure = Object.assign(new Error('Command failed: acesso negado'), { code: 5 });
  await assert.rejects(listener(8765, async () => { throw failure; }), (error) => error === failure);
});
