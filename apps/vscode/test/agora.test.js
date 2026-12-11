'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const agora = require('../lib/agora');

const NOW = Date.parse('2026-12-10T19:00:00-03:00');

test('três conversas aparecem com tarefa e estado corretos, com o turno ativo primeiro', () => {
  const chats = [
    { agente: 'claude', conversa: 'a', estado: 'terminou', numero: 253, titulo: 'Compactar cards', ts: '2026-12-10T18:00:00-03:00', proxima_etapa: 'abrir o PR' },
    { agente: 'claude', conversa: 'b', estado: 'precisa de voce', numero: 254, titulo: 'Respostas curtas', ts: '2026-12-10T18:50:00-03:00' },
    { agente: 'codex', conversa: 'c', estado: 'trabalhando', numero: 252, titulo: 'Retomar entre agentes', titulo_chat: 'Conversas do YABook', ts: '2026-12-10T18:58:00-03:00' },
  ];
  const sorted = agora.order(chats).map((chat) => agora.describe(chat, NOW));
  assert.deepEqual(sorted.map((item) => item.description), ['trabalhando · há 2 min', 'trabalho concluído · há 10 min', 'trabalho concluído · há 1 h']);
  assert.equal(sorted[0].label, 'Codex · @252 · Conversas do YABook');
  assert.equal(sorted[0].icon, 'sync~spin');
  assert.equal(sorted[1].icon, 'circle-filled');
  assert.equal(agora.describe(chats[1], NOW, { [agora.completionKey(chats[1])]: chats[1].ts }).icon, 'check');
  assert.match(sorted[2].tooltip, /Próxima etapa: abrir o PR/);
});

test('conversa sem tarefa e estado desconhecido não quebram', () => {
  const item = agora.describe({ agente: 'outro', estado: 'xyz', ts: 'inválido' }, NOW);
  assert.equal(item.label, 'outro · Conversa sem título');
  assert.equal(item.description, 'trabalho concluído');
});

test('status bar mostra tarefa e próximo passo; sync só em erro ou andamento', () => {
  const task = { numero: 253, titulo: 'Compactar cards', proximo_passo: 'Abrir o PR do quadro' };
  assert.equal(agora.statusBar(task).text, '$(tasklist) @253 Abrir o PR do quadro');
  assert.equal(agora.statusBar(task, { problem: true, detail: 'plugin: erro' }).text, '$(warning) @253 Abrir o PR do quadro');
  assert.match(agora.statusBar(task, { problem: true, detail: 'plugin: erro' }).tooltip, /plugin: erro/);
  assert.equal(agora.statusBar(task, { syncing: true }).text, '$(sync~spin) @253 Abrir o PR do quadro');
  assert.equal(agora.statusBar(null).text, '$(tasklist) YABook');
});

test('status bar mostra as rodadas por revisar', () => {
  const task = { numero: 253, titulo: 'Compactar cards', proximo_passo: 'Abrir o PR' };
  assert.equal(agora.statusBar(task, {}, 2).text, '$(tasklist) @253 Abrir o PR · 2 por revisar');
  assert.match(agora.statusBar(task, {}, 2).tooltip, /2 rodada\(s\) de alterações do agente por revisar/);
  assert.equal(agora.statusBar(task, {}, 0).text, '$(tasklist) @253 Abrir o PR');
});

test('abre a conversa do agente por ID e recusa rotas arbitrárias', () => {
  const conversa = 'cd40391b-cd53-4398-b6f7-0d21f4e7eb4a';
  assert.equal(agora.conversationUri({ agente: 'codex', conversa }, 'vscode'), `vscode://openai.chatgpt/local/${conversa}`);
  assert.equal(agora.conversationUri({ agente: 'claude', conversa }, 'vscode'), `vscode://anthropic.claude-code/open?session=${conversa}`);
  assert.equal(agora.conversationUri({ agente: 'claude', conversa: 'xyz&prompt=texto' }, 'vscode'), null);
});

test('marca a nova conclusão até abrir aquela versão do chat', () => {
  const chat = { agente: 'codex', conversa: 'sessao', estado: 'terminou', ts: '2026-12-10T18:00:00-03:00' };
  const seen = { [agora.completionKey(chat)]: chat.ts };
  assert.equal(agora.describe(chat, NOW).icon, 'circle-filled');
  assert.match(agora.describe(chat, NOW).tooltip, /Conclusão ainda não aberta/);
  assert.equal(agora.describe(chat, NOW, seen).icon, 'check');
  assert.equal(agora.describe({ ...chat, ts: '2026-12-10T18:10:00-03:00' }, NOW, seen).icon, 'circle-filled');
  assert.equal(agora.describe({ ...chat, estado: 'trabalhando' }, NOW, seen).unread, false);
});
