'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const hours = require('../lib/agora-hours');
const view = require('../lib/agora-view');

const NOW = Date.parse('2026-12-18T12:00:00-03:00');
const loose = (conversa, ts, minutos = 90) => ({ sessao: `s-${conversa}`, agente: 'claude', conversa, ts, minutos, titulo_chat: 'Conferir <b>' });
const options = { now: NOW, seen: {}, scheme: 'vscode', hasCentral: false };

function host({ picks = [], input, fail } = {}) {
  const log = { calls: [], info: [], errors: [], lists: [] };
  const vscode = {
    QuickPickItemKind: { Separator: -1 },
    window: {
      showQuickPick: async (items) => { log.lists.push(items); return picks.shift()?.(items); },
      showInputBox: async () => input,
      showInformationMessage: (text) => { log.info.push(text); }, showErrorMessage: (text) => { log.errors.push(text); },
    },
  };
  const service = { cli: async (...args) => {
    log.calls.push(args);
    if (args[0] === 'recent') return [{ id: 't1', numero: 1, titulo: 'Recente', coluna: 'andamento' }, { id: 'q', tipo: 'pergunta', titulo: 'Pergunta' }];
    if (args[0] === 'search') return { tarefas: [{ id: 't2', numero: 2, titulo: 'Achada', coluna: 'backlog' }] };
    if (args[0] === 'show') return { data: { id: 't9', numero: 9, titulo: 'Pelo número', coluna: 'backlog' } };
    if (fail && args.includes('--apply')) throw new Error(fail);
    return { approval_hash: 'h1', minutos: 90 };
  } };
  return { vscode, service, log };
}

const chat = { agente: 'claude', conversa: 'a', titulo_chat: 'Conferir', soltas: { sessao: 's-a', minutos: 90 } };
const byLabel = (text) => (items) => items.find((item) => item.kind === undefined && item.label.includes(text));

test('duração curta em horas e minutos', () => {
  assert.deepEqual([15, 30, 60, 90, 545].map(hours.duration), ['15min', '30min', '1h', '1h30', '9h05']);
});

test('horas entram na conversa da lista, e a que saiu da lista volta sem tarefa', () => {
  const chats = [{ agente: 'claude', conversa: 'a', estado: 'trabalhando', tarefa: 't1', ts: '2026-12-18T11:00:00-03:00' },
    { agente: 'codex', conversa: 'b', estado: 'terminou', ts: '2026-12-18T10:00:00-03:00' }];
  const all = hours.withLooseHours(chats, [loose('a', '2026-12-18T11:00:00-03:00'), loose('c', '2026-12-17T10:00:00-03:00', 30)]);
  assert.deepEqual(all.map((item) => [item.conversa, item.estado, item.soltas?.minutos]), [['a', 'trabalhando', 90], ['b', 'terminou', undefined], ['c', 'livre', 30]]);
  assert.deepEqual(all.map((item) => hours.isOlder(item, NOW)), [false, false, true]);
  assert.deepEqual(hours.withLooseHours(chats, undefined), chats);  // plugin antigo não manda as horas
});

test('linha mostra o total e o botão com nome acessível e texto escapado', () => {
  const [item] = hours.withLooseHours([], [loose('c', '2026-12-18T10:00:00-03:00')]);
  const markup = view.chatRow(item, 'key', options);
  assert.match(markup, /1h30 sem tarefa<\/span><button class="small" data-key="key" data-action="hours"/);
  assert.match(markup, /aria-label="Escolher a tarefa de 1h30 de Conferir &lt;b&gt;"/);
  assert.match(markup, /aria-hidden="true">○<\/span>Claude<\/span>/);
  assert.doesNotMatch(view.chatRow({ ...item, soltas: undefined }, 'key', options), /data-action="hours"/);
});

test('escolher uma tarefa recente grava com o hash da prévia', async () => {
  const { vscode, service, log } = host({ picks: [byLabel('Recente')] });
  assert.equal(await hours.resolveHours({ vscode, service, chat }), true);
  assert.ok(!log.lists[0].some((item) => item.label === 'Pergunta'));
  assert.deepEqual(log.calls.slice(1), [['retroativo', '--sessao', 's-a', '--tarefa', 't1'],
    ['retroativo', '--sessao', 's-a', '--tarefa', 't1', '--apply', '--approval-hash', 'h1']]);
  assert.deepEqual(log.info, ['YABook: 1h30 em @1 Recente.']);
});

test('busca por texto ou por número leva à tarefa', async () => {
  const text = host({ picks: [byLabel('Buscar'), byLabel('Achada')], input: 'limite' });
  await hours.resolveHours({ ...text, chat });
  assert.deepEqual(text.log.calls[1], ['search', 'limite', '--limit', '50']);
  assert.ok(text.log.calls.at(-1).includes('t2'));
  const number = host({ picks: [byLabel('Buscar'), byLabel('Pelo número')], input: ' @9 ' });
  await hours.resolveHours({ ...number, chat });
  assert.deepEqual(number.log.calls[1], ['show', '@9']);
  assert.ok(number.log.calls.at(-1).includes('t9'));
});

test('não contar descarta; desistir, sync recusado ou erro não gravam', async () => {
  const discard = host({ picks: [byLabel('Não contar')] });
  assert.equal(await hours.resolveHours({ ...discard, chat }), true);
  assert.deepEqual(discard.log.calls.at(-1), ['retroativo', '--sessao', 's-a', '--descartar', '--apply', '--approval-hash', 'h1']);
  const quit = host();
  assert.equal(await hours.resolveHours({ ...quit, chat }), false);
  const blocked = host({ picks: [byLabel('Recente')] });
  assert.equal(await hours.resolveHours({ ...blocked, chat, ready: async () => false }), false);
  for (const { log } of [quit, blocked]) assert.deepEqual(log.calls.map(([name]) => name), ['recent']);
  const changed = host({ picks: [byLabel('Recente')], fail: 'As horas deste chat mudaram. Escolha de novo.' });
  assert.equal(await hours.resolveHours({ ...changed, chat }), false);
  assert.match(changed.log.errors[0], /mudaram/);
});

test('chat com tarefa oferece primeiro a dele', async () => {
  const own = host({ picks: [(items) => items[0]] });
  await hours.resolveHours({ ...own, chat: { ...chat, tarefa: 't7', numero: 7, titulo: 'Do chat' } });
  assert.ok(own.log.calls.at(-1).includes('t7'));
});

test('retrospectiva aparece quando pronta e volta no dia seguinte ao Depois', () => {
  const retro = { pronta: true, entregas: 54, dias: 1 };
  const today = hours.localDay(NOW);
  assert.equal(hours.retroVisible(retro, undefined, NOW), true);
  assert.equal(hours.retroVisible(retro, today, NOW), false);
  assert.equal(hours.retroVisible(retro, today, NOW + 86400000), true);
  assert.equal(hours.retroVisible({ ...retro, pronta: false }, undefined, NOW), false);
  assert.equal(hours.retroVisible(undefined, undefined, NOW), false);
  assert.match(view.retroNotice(retro), /54 entregas em 1 dia<\/span>/);
});
