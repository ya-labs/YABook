'use strict';
// Painel "Agora": conversas de agente recentes (`yabook_tasks.py conversas`) e texto da status bar.

const STATES = {
  trabalhando: { label: 'trabalhando', icon: 'sync~spin' },
  'precisa de voce': { label: 'precisa de você', icon: 'bell' },
  terminou: { label: 'terminou', icon: 'check' },
};

const AGENTS = { claude: 'Claude', codex: 'Codex' };

function agentName(value) {
  return AGENTS[value] || value || 'Agente';
}

function clip(text, max) {
  const value = String(text || '').replace(/\s+/g, ' ').trim();
  return value.length > max ? `${value.slice(0, max - 1).trimEnd()}…` : value;
}

// "há 5 min", "há 2 h" ou a data curta, para a descrição do item.
function ago(ts, now = Date.now()) {
  const moment = Date.parse(ts);
  if (!Number.isFinite(moment)) return '';
  const minutes = Math.max(0, Math.floor((now - moment) / 60000));
  if (minutes < 1) return 'agora';
  if (minutes < 60) return `há ${minutes} min`;
  if (minutes < 1440) return `há ${Math.floor(minutes / 60)} h`;
  return `há ${Math.floor(minutes / 1440)} d`;
}

function completionKey(chat) {
  if (chat.estado !== 'terminou' || !chat.agente || !chat.conversa || !chat.ts) return null;
  return JSON.stringify([chat.agente, chat.conversa]);
}

function hasUnreadCompletion(chat, seen) {
  const key = completionKey(chat);
  return key !== null && seen[key] !== chat.ts;
}

// Dados de um item da árvore: rótulo, descrição, tooltip e ícone.
function describe(chat, now = Date.now(), seen = {}) {
  const state = STATES[chat.estado] || STATES.terminou;
  const task = chat.numero ? `@${chat.numero} ${chat.titulo || ''}`.trim() : chat.titulo || 'sem tarefa';
  const title = chat.titulo_chat || 'Conversa sem título';
  const unread = hasUnreadCompletion(chat, seen);
  const tooltip = [`${agentName(chat.agente)} · ${state.label}`, unread && 'Conclusão ainda não aberta', title, task, chat.epico && `Épico: @${chat.epico}`,
    chat.resultado && `Resultado: ${chat.resultado}`, chat.proxima_etapa && `Próxima etapa: ${chat.proxima_etapa}`,
    chat.maquina && `Máquina: ${chat.maquina}`].filter(Boolean).join('\n');
  return {
    label: `${agentName(chat.agente)} · ${chat.numero ? `@${chat.numero} · ` : ''}${clip(title, 55)}`,
    description: [state.label, ago(chat.ts, now)].filter(Boolean).join(' · '),
    tooltip, icon: unread ? 'circle-filled' : state.icon, unread, task: chat.tarefa || null,
  };
}

// Os hosts aceitam IDs de sessão UUID. Nunca encaminhe outra entrada como rota ou parâmetro.
function conversationUri(chat, scheme) {
  const id = chat.conversa;
  if (typeof id !== 'string' || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id)) return null;
  if (chat.agente === 'codex') return `${scheme}://openai.chatgpt/local/${id}`;
  if (chat.agente === 'claude') return `${scheme}://anthropic.claude-code/open?session=${id}`;
  return null;
}

// Ordem: precisa de você, trabalhando, terminou; dentro de cada, o mais recente primeiro.
function order(chats) {
  const rank = { 'precisa de voce': 0, trabalhando: 1, terminou: 2 };
  return [...chats].sort((a, b) => (rank[a.estado] ?? 3) - (rank[b.estado] ?? 3) || String(b.ts).localeCompare(String(a.ts)));
}

// Status bar: tarefa ativa e próximo passo; o sync só aparece em erro ou em andamento, o resto vai ao tooltip.
function statusBar(task, sync = {}, toReview = 0) {
  const base = task && task.titulo
    ? `${task.numero ? `@${task.numero} ` : ''}${clip(task.proximo_passo || task.titulo, 40)}`
    : 'YABook';
  const prefix = sync.syncing ? '$(sync~spin)' : sync.problem ? '$(warning)' : '$(tasklist)';
  const tooltip = [task && task.titulo && `${task.titulo}${task.proximo_passo ? `\nPróximo passo: ${task.proximo_passo}` : ''}`,
    sync.detail].filter(Boolean).join('\n\n') || 'Sincronizar memória e Tasks';
  const review = toReview > 0 ? ` · ${toReview} por revisar` : '';
  return { text: `${prefix} ${base}${review}`, tooltip: toReview > 0 ? `${tooltip}\n\n${toReview} rodada(s) de alterações do agente por revisar` : tooltip };
}

module.exports = { completionKey, conversationUri, describe, order, statusBar, ago, clip, agentName };
