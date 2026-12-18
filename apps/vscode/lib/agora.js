'use strict';
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
// Painel "Agora": conversas de agente recentes (`yabook_tasks.py conversas`) e texto da status bar.

const STATES = {
  trabalhando: { label: 'trabalhando', icon: 'sync~spin' },
  aguardando: { label: 'aguardando', icon: 'check' },
  terminou: { label: 'trabalho concluído', icon: 'check' },
  livre: { label: 'sem tarefa', icon: 'circle-outline' },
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

function chatKey(chat) {
  return JSON.stringify([chat.agente, chat.conversa]);
}

function completionKey(chat) {
  if (!['terminou', 'precisa de voce'].includes(chat.estado) || !chat.agente || !chat.conversa || !chat.ts) return null;
  return chatKey(chat);
}

function hasUnreadCompletion(chat, seen) {
  const key = completionKey(chat);
  return key !== null && seen[key] !== chat.ts;
}

// Dados de um item da árvore: rótulo, descrição, tooltip e ícone.
function describe(chat, now = Date.now(), seen = {}) {
  const state = STATES[chat.estado] || STATES.terminou;
  const status = chat.estado === 'aguardando' && chat.aguardando
    ? `aguardando ${clip(chat.aguardando, 80)}` : state.label;
  const task = chat.numero ? `@${chat.numero} ${chat.titulo || ''}`.trim() : chat.titulo || 'sem tarefa';
  const title = chat.titulo_chat || 'Conversa sem título';
  const unread = hasUnreadCompletion(chat, seen);
  const tooltip = [`${agentName(chat.agente)} · ${status}`, unread && 'Conclusão ainda não aberta', title, task, chat.epico && `Épico: @${chat.epico}`,
    chat.resultado && `Resultado: ${chat.resultado}`, chat.proxima_etapa && `Próxima etapa: ${chat.proxima_etapa}`,
    chat.maquina && `Máquina: ${chat.maquina}`].filter(Boolean).join('\n');
  return {
    label: `${agentName(chat.agente)} ${clip(title, 55)}`,
    description: [status, ago(chat.ts, now)].filter(Boolean).join(' · '),
    tooltip, icon: unread ? 'circle-filled' : state.icon, unread, task: chat.tarefa || null,
  };
}

const SUBAGENT_STATES = { trabalhando: '⟳', terminou: '✓', parado: '–' };

// "claude-opus-5-5" e "opus" viram "Opus".
function modelName(value) {
  const family = /(?:^|-)(fable|mythos|opus|sonnet|haiku)(?=-|$)/i.exec(value || '');
  return family ? family[1][0].toUpperCase() + family[1].slice(1).toLowerCase() : value || '';
}

// Subagente de um chat do Claude (#856): símbolo, descrição e a linha de modelo e tempo.
function describeSubagent(item, now = Date.now()) {
  const working = item.estado === 'trabalhando';
  const time = ago(working ? item.desde : item.ts, now);
  const status = working ? `trabalhando ${time}` : item.estado === 'terminou' ? `concluído ${time}` : `sem atividade ${time}`;
  return { symbol: SUBAGENT_STATES[item.estado] || SUBAGENT_STATES.parado, title: clip(item.descricao, 120) || 'Subagente',
    detail: [modelName(item.modelo), status].filter(Boolean).join(' · ') };
}

function workingSubagents(chat) {
  return (chat.subagentes || []).filter((item) => item.estado === 'trabalhando').length;
}

// Os hosts aceitam IDs de sessão UUID. Nunca encaminhe outra entrada como rota ou parâmetro.
function conversationUri(chat, scheme) {
  const id = chat.conversa;
  if (typeof id !== 'string' || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id)) return null;
  if (chat.agente === 'codex') return `${scheme}://openai.chatgpt/local/${id}`;
  if (chat.agente === 'claude') return `${scheme}://anthropic.claude-code/open?session=${id}`;
  return null;
}

const CENTRAL_COMMAND = 'agrosys.abrirChamado';

async function claudeSessionAvailable(id, configDir = process.env.CLAUDE_CONFIG_DIR || path.join(os.homedir(), '.claude')) {
  const projects = path.join(configDir, 'projects');
  const folders = await fs.readdir(projects, { withFileTypes: true }).catch(() => []);
  for (const folder of folders) {
    if (!folder.isDirectory() && !folder.isSymbolicLink()) continue;
    const session = await fs.stat(path.join(projects, folder.name, `${id}.jsonl`)).catch(() => null);
    if (session?.isFile() && session.size > 0) return true;
  }
  return false;
}

async function openConversation(vscode, chat, warn = console.warn, configDir) {
  const target = chat && conversationUri(chat, vscode.env.uriScheme);
  if (!target) return false;
  if (chat.agente === 'claude') {
    if (!await claudeSessionAvailable(chat.conversa, configDir)) {
      vscode.window.showWarningMessage('O histórico desta conversa do Claude não está disponível nesta máquina.');
      return false;
    }
    try {
      await vscode.commands.executeCommand('claude-vscode.editor.open',
        chat.conversa, undefined, undefined, undefined, undefined,
        { programmatic: 'honor-preferred-location' });
      return true;
    } catch (error) {
      warn(`[YABook] Abertura do Claude pelo comando falhou: ${error.message || error}. Tentando pela URI.`);
    }
  }
  const uri = vscode.Uri.parse(target);
  if (vscode.extensions.getExtension(uri.authority) && await vscode.env.openExternal(uri)) return true;
  vscode.window.showWarningMessage('Não foi possível abrir a conversa na extensão do agente.');
  return false;
}

function filterChats(chats, hide) {
  const visible = hide ? chats.filter((chat) => !demandNumber(chat)) : chats;
  return { visible, hidden: chats.length - visible.length };
}

// Num turno em andamento conta o início dele, então remover a conversa durante o turno vale até ele terminar (#823).
function activityAt(chat) {
  return Date.parse((chat.estado === 'trabalhando' && chat.turno_desde) || chat.ts) || 0;
}

// A conversa removida volta com atividade posterior à remoção.
function isRemoved(chat, removed) {
  const at = removed[chatKey(chat)];
  return at !== undefined && activityAt(chat) <= at;
}

// Novo registro de remoções, sem as conversas que já voltaram ou saíram do histórico.
function withRemoval(removed, chats, key, now = Date.now()) {
  const kept = chats.filter((chat) => isRemoved(chat, removed)).map(chatKey);
  const target = chats.find((chat) => chatKey(chat) === key);
  return { ...Object.fromEntries(kept.map((item) => [item, removed[item]])), [key]: Math.max(now, target ? activityAt(target) : 0) };
}

function withoutRemovals(removed, keys) {
  return Object.fromEntries(Object.entries(removed).filter(([key]) => !keys.includes(key)));
}

function demandNumber(task) {
  const value = String(task?.demanda ?? '');
  return /^\d+$/.test(value) && Number.isSafeInteger(Number(value)) && Number(value) > 0 ? Number(value) : null;
}

// Última atividade primeiro, qualquer que seja o estado ou o agente (#809): o ícone mostra o estado.
function order(chats) {
  const at = (chat) => Date.parse(chat.ts) || 0;
  return [...chats].sort((a, b) => at(b) - at(a));
}

// Status bar: tarefa ativa e próximo passo; o sync só aparece em erro ou em andamento, o resto vai ao tooltip.
function statusBar(task, sync = {}) {
  const base = task && task.titulo
    ? `${task.numero ? `@${task.numero} ` : ''}${clip(task.proximo_passo || task.titulo, 40)}`
    : 'YABook';
  const prefix = sync.syncing ? '$(sync~spin)' : sync.problem ? '$(warning)' : '$(tasklist)';
  const tooltip = [task && task.titulo && `${task.titulo}${task.proximo_passo ? `\nPróximo passo: ${task.proximo_passo}` : ''}`,
    sync.detail].filter(Boolean).join('\n\n') || 'Sincronizar memória e Tasks';
  return { text: `${prefix} ${base}`, tooltip };
}

module.exports = { CENTRAL_COMMAND, openConversation, filterChats, demandNumber, chatKey, isRemoved, withRemoval, withoutRemovals, completionKey, conversationUri, describe, describeSubagent, workingSubagents, order, statusBar, ago, clip, agentName };
