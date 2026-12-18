'use strict';
// Horas sem tarefa no painel Agora (#878): a pessoa escolhe a tarefa pelo botão, sem passar pelo agente.

const { chatKey, clip } = require('./agora');

const SEARCH = 'buscar';
const DISCARD = 'descartar';

function duration(minutes) {
  const hours = Math.floor(minutes / 60), rest = minutes % 60;
  return hours ? `${hours}h${rest ? String(rest).padStart(2, '0') : ''}` : `${rest}min`;
}

// Junta as horas à conversa da lista; a que só tem horas entra como conversa sem tarefa.
function withLooseHours(chats, loose = []) {
  const pending = new Map(loose.map((item) => [chatKey(item), item]));
  const listed = chats.map((chat) => {
    const item = pending.get(chatKey(chat));
    if (!item) return chat;
    pending.delete(chatKey(chat));
    return { ...chat, soltas: { sessao: item.sessao, minutos: item.minutos } };
  });
  return [...listed, ...[...pending.values()].map((item) => ({
    agente: item.agente, conversa: item.conversa, ts: item.ts, titulo_chat: item.titulo_chat, estado: 'livre',
    tarefa: null, soltas: { sessao: item.sessao, minutos: item.minutos },
  }))];
}

// Conversa que só aparece pelas horas e parou antes de hoje: vai para a seção recolhida.
function isOlder(chat, now = Date.now()) {
  return chat.estado === 'livre' && new Date(chat.ts).toDateString() !== new Date(now).toDateString()
    && Date.parse(chat.ts) < now;
}

function taskItem(task, detail) {
  return { label: task.titulo || task.id, description: [task.numero && `@${task.numero}`, detail || task.coluna].filter(Boolean).join(' · '),
    id: task.id, numero: task.numero };
}

async function pickTask(vscode, service, chat) {
  const title = `${duration(chat.soltas.minutos)} sem tarefa · ${clip(chat.titulo_chat, 60) || 'Conversa sem título'}`;
  const options = { title, matchOnDescription: true };
  const recent = (await service.cli('recent', '--limit', '40')).filter((task) => task.tipo !== 'pergunta' && task.id !== chat.tarefa);
  const separator = (label) => ({ label, kind: vscode.QuickPickItemKind.Separator });
  const picked = await vscode.window.showQuickPick([
    ...(chat.tarefa ? [taskItem({ id: chat.tarefa, titulo: chat.titulo, numero: chat.numero }, 'tarefa deste chat')] : []),
    { label: '$(search) Buscar outra tarefa…', action: SEARCH },
    { label: '$(circle-slash) Não contar estas horas', action: DISCARD },
    separator('Recentes'), ...recent.map((task) => taskItem(task)),
  ], { ...options, placeHolder: 'Escolha a tarefa que recebe as horas deste chat' });
  if (picked?.action !== SEARCH) return picked;
  const query = await vscode.window.showInputBox({ title, prompt: 'Buscar por título, @número, chamado ou issue' });
  if (!query?.trim()) return undefined;
  const number = /^@(\d+)$/.exec(query.trim());
  const found = number
    ? [(await service.cli('show', query.trim())).data]
    : (await service.cli('search', query.trim(), '--limit', '50')).tarefas || [];
  const tasks = found.filter((task) => task.tipo !== 'pergunta');
  if (!tasks.length) {
    vscode.window.showInformationMessage('YABook: nenhuma tarefa encontrada.');
    return undefined;
  }
  return vscode.window.showQuickPick(tasks.map((task) => taskItem(task)), { ...options, placeHolder: 'Escolha a tarefa' });
}

// A prévia traz o hash das horas mostradas: se o chat ganhar horas no meio do caminho, nada é gravado.
async function resolveHours({ vscode, service, chat, ready = async () => true }) {
  try {
    const picked = await pickTask(vscode, service, chat);
    if (!picked || !(await ready())) return false;
    const target = ['retroativo', '--sessao', chat.soltas.sessao,
      ...(picked.action === DISCARD ? ['--descartar'] : ['--tarefa', picked.id])];
    const plan = await service.cli(...target);
    await service.cli(...target, '--apply', '--approval-hash', plan.approval_hash);
    const amount = duration(plan.minutos);
    vscode.window.showInformationMessage(picked.action === DISCARD
      ? `YABook: ${amount} fora da contagem. O chat segue sem tarefa.`
      : `YABook: ${amount} em ${picked.numero ? `@${picked.numero} ` : ''}${clip(picked.label, 60)}.`);
    return true;
  } catch (error) {
    vscode.window.showErrorMessage(`YABook: horas sem tarefa: ${error.message}`);
    return false;
  }
}

const RETRO_COMMAND = '$yabook plan retro';

function localDay(now = Date.now()) {
  const date = new Date(now);
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()].map((part) => String(part).padStart(2, '0')).join('-');
}

// "Depois" guarda o dia: o aviso volta no seguinte.
function retroVisible(retro, postponed, now = Date.now()) {
  return Boolean(retro?.pronta) && postponed !== localDay(now);
}

module.exports = { duration, withLooseHours, isOlder, resolveHours, retroVisible, localDay, RETRO_COMMAND };
