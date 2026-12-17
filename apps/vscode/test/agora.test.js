'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const agora = require('../lib/agora');

const NOW = Date.parse('2026-12-10T19:00:00-03:00');

test('três conversas aparecem com tarefa e estado corretos, da mais recente para a mais antiga', () => {
  const chats = [
    { agente: 'claude', conversa: 'a', estado: 'terminou', numero: 253, titulo: 'Compactar cards', ts: '2026-12-10T18:00:00-03:00', proxima_etapa: 'abrir o PR' },
    { agente: 'claude', conversa: 'b', estado: 'precisa de voce', numero: 254, titulo: 'Respostas curtas', ts: '2026-12-10T18:50:00-03:00' },
    { agente: 'codex', conversa: 'c', estado: 'trabalhando', numero: 252, titulo: 'Retomar entre agentes', titulo_chat: 'Conversas do YABook', ts: '2026-12-10T18:58:00-03:00' },
  ];
  const sorted = agora.order(chats).map((chat) => agora.describe(chat, NOW));
  assert.deepEqual(sorted.map((item) => item.description), ['trabalhando · há 2 min', 'trabalho concluído · há 10 min', 'trabalho concluído · há 1 h']);
  assert.equal(sorted[0].label, 'Codex Conversas do YABook');
  assert.equal(sorted[0].icon, 'sync~spin');
  assert.equal(sorted[1].icon, 'circle-filled');
  assert.equal(agora.describe(chats[1], NOW, { [agora.completionKey(chats[1])]: chats[1].ts }).icon, 'check');
  assert.match(sorted[2].tooltip, /Próxima etapa: abrir o PR/);
});

test('conversa sem tarefa e estado desconhecido não quebram', () => {
  const item = agora.describe({ agente: 'outro', estado: 'xyz', ts: 'inválido' }, NOW);
  assert.equal(item.label, 'outro Conversa sem título');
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

test('Claude abre na posição preferida e cai para a URI quando o comando falha', async (t) => {
  const conversa = 'cd40391b-cd53-4398-b6f7-0d21f4e7eb4a';
  const chat = { agente: 'claude', conversa };
  const configDir = await fs.mkdtemp(path.join(os.tmpdir(), 'yabook-claude-'));
  t.after(() => fs.rm(configDir, { recursive: true, force: true }));
  const project = path.join(configDir, 'projects', 'workspace');
  await fs.mkdir(project, { recursive: true });
  const calls = [];
  const notices = [];
  const warnings = [];
  const vscode = {
    commands: { executeCommand: async (...args) => calls.push(args) },
    window: { showWarningMessage: (message) => notices.push(message) },
    env: { uriScheme: 'vscode', openExternal: async (uri) => { calls.push(uri); return true; } },
    Uri: { parse: (uri) => ({ href: uri, authority: new URL(uri).host }) },
    extensions: { getExtension: (authority) => authority === 'anthropic.claude-code' },
  };
  assert.equal(await agora.openConversation(vscode, chat, undefined, configDir), false);
  assert.deepEqual(calls, []);
  assert.match(notices[0], /histórico.*não está disponível/);
  await fs.writeFile(path.join(project, `${conversa}.jsonl`), '{}\n');
  assert.equal(await agora.openConversation(vscode, chat, undefined, configDir), true);
  assert.deepEqual(calls, [['claude-vscode.editor.open', conversa, undefined, undefined, undefined, undefined,
    { programmatic: 'honor-preferred-location' }]]);
  vscode.commands.executeCommand = async () => { throw new Error('comando indisponível'); };
  assert.equal(await agora.openConversation(vscode, chat, (message) => warnings.push(message), configDir), true);
  assert.equal(calls[1].href, `vscode://anthropic.claude-code/open?session=${conversa}`);
  assert.match(warnings[0], /comando indisponível/);
  vscode.env.openExternal = async () => false;
  assert.equal(await agora.openConversation(vscode, chat, () => {}, configDir), false);
});

test('espera identifica o responsável sem realçar conclusão não lida', () => {
  const chat = { agente: 'claude', conversa: 'sessao', estado: 'aguardando', aguardando: 'Infra',
    ts: '2026-12-10T18:00:00-03:00' };
  const item = agora.describe(chat, NOW);
  assert.equal(item.description, 'aguardando Infra · há 1 h');
  assert.equal(item.icon, 'check');
  assert.equal(item.unread, false);
});

test('filtro oculta só conversas ligadas a chamados e o atalho recebe o número', () => {
  const chats = [{ tarefa: 'chamado', demanda: '325827' }, { tarefa: 'projeto', projeto: '6549' }, {}];
  assert.deepEqual(agora.filterChats(chats, true), { visible: chats.slice(1), hidden: 1 });
  assert.deepEqual(agora.filterChats(chats, false), { visible: chats, hidden: 0 });
  assert.equal(agora.demandNumber(chats[0]), 325827);
  assert.equal(agora.demandNumber({ demanda: '325827/2' }), null);
});

test('conversa removida sai da lista até ter atividade nova ou ser restaurada (#823)', () => {
  const at = Date.parse('2026-12-10T18:30:00-03:00');
  const chat = { agente: 'claude', conversa: 'a', estado: 'terminou', ts: '2026-12-10T18:00:00-03:00' };
  const other = { agente: 'codex', conversa: 'a', estado: 'terminou', ts: '2026-12-10T18:00:00-03:00' };
  const removed = agora.withRemoval({}, [chat, other], agora.chatKey(chat), at);
  assert.equal(agora.isRemoved(chat, removed), true);
  assert.equal(agora.isRemoved(other, removed), false);
  const again = { ...chat, estado: 'trabalhando', ts: '2026-12-10T18:40:00-03:00', turno_desde: '2026-12-10T18:40:00-03:00' };
  assert.equal(agora.isRemoved(again, removed), false);
  const both = agora.withRemoval(removed, [chat, other], agora.chatKey(other), at);
  assert.deepEqual(agora.withoutRemovals(both, [agora.chatKey(chat)]), { [agora.chatKey(other)]: at });
  // Relógio atrás do horário da conversa não anula a remoção.
  assert.equal(agora.isRemoved(chat, agora.withRemoval({}, [chat], agora.chatKey(chat), 0)), true);
  // Ao remover outra, saem do registro a que já voltou e a que não está mais no histórico.
  const stale = { ...removed, [agora.chatKey({ agente: 'codex', conversa: 'antiga' })]: at };
  assert.deepEqual(agora.withRemoval(stale, [again, other], agora.chatKey(other), at), { [agora.chatKey(other)]: at });
});

test('conversa removida durante um turno só volta quando ele termina (#823)', () => {
  const at = Date.parse('2026-12-10T18:30:00-03:00');
  const working = { agente: 'codex', conversa: 'a', estado: 'trabalhando', turno_desde: '2026-12-10T18:20:00-03:00',
    ts: '2026-12-10T18:45:00-03:00' };  // o Codex atualiza o horário durante o turno
  const removed = { [agora.chatKey(working)]: at };
  assert.equal(agora.isRemoved(working, removed), true);
  assert.equal(agora.isRemoved({ ...working, estado: 'terminou', turno_desde: null }, removed), false);
});

test('toda conversa tem o botão de remover, mesmo sem outras ações (#823)', () => {
  const { chatRow } = require('../lib/agora-view');
  const options = { now: NOW, seen: {}, scheme: 'vscode', hasCentral: false };
  const markup = chatRow({ agente: 'outro', titulo: 'Solta <b>' }, 'key', options);
  assert.match(markup, /data-action="remove"[^>]*aria-label="Remover Solta &lt;b&gt; do painel"/);
  assert.doesNotMatch(markup, /data-action="actions"/);
});

test('chats do mesmo agente $n ficam cada um na posição da própria atividade e usam o título do chat (#809)', () => {
  const chats = [
    { agente: 'claude', conversa: 'a', agente_id: 1, agente_chave: 'casa-1.json', estado: 'terminou', numero: 358, titulo: 'Planejar agentes', ts: '2026-12-10T17:00:00-03:00' },
    { agente: 'claude', conversa: 'b', estado: 'terminou', numero: 254, titulo: 'Avulso', ts: '2026-12-10T18:00:00-03:00' },
    { agente: 'codex', conversa: 'c', agente_id: 1, agente_chave: 'casa-1.json', estado: 'trabalhando', numero: 358, titulo: 'Planejar agentes', titulo_chat: '$1 @358 Agentes', ts: '2026-12-10T18:58:00-03:00' },
  ];
  const sorted = agora.order(chats);
  assert.deepEqual(sorted.map((chat) => chat.conversa), ['c', 'b', 'a']);
  assert.equal(agora.describe(sorted[0], NOW).label, 'Codex $1 @358 Agentes');
  assert.equal(agora.describe(sorted[1], NOW).label, 'Claude Conversa sem título');
  assert.equal(agora.describe(sorted[2], NOW).label, 'Claude Conversa sem título');
});

test('a conversa mais recente fica acima da mais antiga, qualquer que seja o estado ou o agente (#809)', () => {
  const chats = [
    { agente: 'codex', conversa: 'trabalhando-antiga', estado: 'trabalhando', ts: '2026-12-10T16:00:00-03:00', turno_desde: '2026-12-10T16:00:00-03:00' },
    { agente: 'claude', conversa: 'limite', estado: 'aguardando', aguardando: 'limite de uso', ts: '2026-12-10T18:30:00-03:00' },
    { agente: 'claude', conversa: 'concluida', estado: 'terminou', ts: '2026-12-10T18:50:00-03:00' },
    { agente: 'codex', conversa: 'pergunta', estado: 'precisa de voce', ts: '2026-12-10T17:00:00-03:00' },
  ];
  assert.deepEqual(agora.order(chats).map((chat) => chat.conversa), ['concluida', 'limite', 'pergunta', 'trabalhando-antiga']);
  assert.deepEqual(chats.map((chat) => chat.conversa), ['trabalhando-antiga', 'limite', 'concluida', 'pergunta']);
});

test('turno parado no limite de uso aparece como aguardando, distinto de trabalhando e de concluído (#809)', () => {
  const { chatRow } = require('../lib/agora-view');
  const options = { now: NOW, seen: {}, scheme: 'vscode', hasCentral: false };
  const chat = { agente: 'claude', conversa: 'sessao', estado: 'aguardando', aguardando: 'limite de uso', ts: '2026-12-10T18:00:00-03:00' };
  const item = agora.describe(chat, NOW);
  assert.equal(item.description, 'aguardando limite de uso · há 1 h');
  assert.equal(item.unread, false);
  assert.match(chatRow(chat, 'key', options), /class="status" aria-hidden="true">◷<\/span>/);
  assert.match(chatRow({ ...chat, estado: 'trabalhando', aguardando: null }, 'key', options), />⟳<\/span>/);
  assert.match(chatRow({ ...chat, estado: 'terminou', aguardando: null }, 'key', { ...options, seen: { [agora.chatKey(chat)]: chat.ts } }), />✓<\/span>/);
});

test('ordena atividade do histórico e rodadas locais pelo instante real', () => {
  const chats = [
    { conversa: 'codex', ts: '2026-12-15T14:05:00Z' },
    { conversa: 'claude', ts: '2026-12-15T11:06:00-03:00' },
  ];
  assert.deepEqual(agora.order(chats).map((chat) => chat.conversa), ['claude', 'codex']);
});

test('Agora mostra título e referências em linhas distintas', () => {
  const { conversationLabel, chatRow } = require('../lib/agora-view');
  const chat = { agente: 'claude', agente_id: 9, agente_rotulo: '$9@trabalho', numero: 224,
    titulo_chat: '$9@trabalho @224 Ferramentas <Agrosys>', tarefa: 'task' };
  assert.deepEqual(conversationLabel(chat), {
    title: 'Ferramentas <Agrosys>', detail: 'Claude $9@trabalho · @224',
  });
  const markup = chatRow(chat, 'key', { now: NOW, seen: {}, scheme: 'vscode', hasCentral: false });
  assert.match(markup, /class="title">Ferramentas &lt;Agrosys&gt;<\/span>\s*<span class="detail">/);
  assert.doesNotMatch(markup, /<Agrosys>/);
  assert.equal(conversationLabel({ agente: 'codex', titulo: 'Filtros do Agora' }).title, 'Filtros do Agora');
  for (const titulo_chat of ['325771 Incluir código', '$1 @247 325771 Incluir código']) {
    assert.equal(conversationLabel({ agente: 'claude', demanda: '325771', titulo_chat }).title, 'Incluir código');
  }
});

const SUBAGENTS = [
  { id: 'a1', descricao: 'Frente <A>', modelo: 'opus', estado: 'trabalhando', desde: '2026-12-17T12:00:00Z', ts: '2026-12-17T12:11:00Z' },
  { id: 'a2', descricao: 'Revisão', modelo: 'claude-haiku-5-5', estado: 'terminou', desde: '2026-12-17T11:00:00Z', ts: '2026-12-17T11:12:00Z' },
  { id: 'a3', descricao: '', modelo: '', estado: 'parado', desde: '2026-12-17T11:00:00Z', ts: '2026-12-17T11:42:00Z' },
];

test('subagentes mostram modelo, estado e tempo (#856)', () => {
  const now = Date.parse('2026-12-17T12:12:00Z');
  assert.deepEqual(SUBAGENTS.map((item) => agora.describeSubagent(item, now)), [
    { symbol: '⟳', title: 'Frente <A>', detail: 'Opus · trabalhando há 12 min' },
    { symbol: '✓', title: 'Revisão', detail: 'Haiku · concluído há 1 h' },
    { symbol: '–', title: 'Subagente', detail: 'sem atividade há 30 min' },
  ]);
});

test('chat com subagente trabalhando perde o ✓ e mantém o destaque de conclusão não aberta (#856)', () => {
  const { chatRow } = require('../lib/agora-view');
  const now = Date.parse('2026-12-17T12:12:00Z');
  const chat = { agente: 'claude', conversa: '5f2f3be8-05b8-5d86-9000-000000000000', estado: 'terminou', ts: '2026-12-17T12:10:00Z',
    titulo_chat: 'Ajustes' };
  const row = (extra) => chatRow({ ...chat, ...extra }, agora.chatKey(chat), { now, seen: {}, scheme: 'vscode' });
  const active = row({ subagentes: SUBAGENTS });
  assert.match(active, /class="status unread" aria-hidden="true">⟳</);
  assert.match(active, /conclusão ainda não aberta, 1 subagente trabalhando/);
  assert.match(active, /<details class="subagents"/);
  assert.match(active, />3 subagentes · 1 trabalhando<\/summary>/);
  assert.ok(active.includes('Frente &lt;A&gt;') && !active.includes('<A>'));
  const finished = row({ subagentes: SUBAGENTS.slice(1) });
  assert.match(finished, /aria-hidden="true">✓</);
  assert.match(finished, />2 subagentes<\/summary>/);
  assert.ok(!row({}).includes('subagents') && !row({ subagentes: [] }).includes('subagents'));
});
