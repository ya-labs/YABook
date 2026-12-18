'use strict';

const { randomBytes } = require('node:crypto');
const agora = require('./agora');
const hours = require('./agora-hours');

function escape(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function plural(total, one, many) {
  return `${total} ${total === 1 ? one : many}`;
}

function conversationLabel(chat) {
  const raw = agora.clip(chat.titulo_chat, Infinity);
  const reference = /^(?:\$\d+(?:@[\w-]+)?\s+)?@\d+(?=\s|$)\s*/;
  const withoutReference = raw.replace(reference, '');
  const code = String(chat.demanda ?? '');
  const title = (code && withoutReference.startsWith(code + ' ')
    ? withoutReference.slice(code.length + 1) : withoutReference)
    || agora.clip(chat.titulo, Infinity) || 'Conversa sem título';
  const agent = [agora.agentName(chat.agente), chat.agente_rotulo || (chat.agente_id && `$${chat.agente_id}`)];
  // As horas da linha de baixo já dizem que falta a tarefa.
  const task = chat.numero ? `@${chat.numero}` : chat.soltas ? null : 'Sem tarefa';
  return { title, detail: [...agent.filter(Boolean), ...(task ? ['·', task] : [])].join(' ') };
}

function chatRow(chat, key, { now, seen, scheme, hasCentral }) {
  const view = agora.describe(chat, now, seen);
  const { title, detail } = conversationLabel(chat);
  // O chat que já respondeu continua em atividade enquanto um subagente dele trabalha (#856).
  const active = agora.workingSubagents(chat);
  const symbol = chat.estado === 'trabalhando' || active ? '⟳'
    : chat.estado === 'aguardando' ? '◷' : chat.estado === 'livre' ? '○' : '✓';
  const status = [view.unread ? 'conclusão ainda não aberta' : view.description.split(' · ')[0],
    active && plural(active, 'subagente trabalhando', 'subagentes trabalhando')].filter(Boolean).join(', ');
  const uri = agora.conversationUri(chat, scheme);
  const canOpen = uri || view.task;
  const hasActions = (view.task && uri) || (hasCentral && agora.demandNumber(chat));
  return `<div class="chat">
    <button class="conversation" data-key="${escape(key)}" data-action="open" title="${escape(view.tooltip)}"
      aria-label="${escape(`${title}. ${detail}. ${status}`)}"${canOpen ? '' : ' disabled'}>
      <span class="title">${escape(title)}</span>
      <span class="detail"><span class="status${view.unread ? ' unread' : ''}" aria-hidden="true">${symbol}</span>${escape(detail)}</span>
    </button>
    <span class="tools">${hasActions ? `<button class="actions" data-key="${escape(key)}" data-action="actions" aria-label="Ações de ${escape(title)}">⋯</button>` : ''}<button class="remove" data-key="${escape(key)}" data-action="remove" title="Remover do painel" aria-label="Remover ${escape(title)} do painel">✕</button></span>
  </div>${looseHours(chat, key, title)}${subagentList(chat, key, title, now)}`;
}

function looseHours(chat, key, title) {
  if (!chat.soltas) return '';
  const amount = hours.duration(chat.soltas.minutos);
  return `<div class="loose"><span>${escape(amount)} sem tarefa</span><button class="small" data-key="${escape(key)}" data-action="hours"
    aria-label="${escape(`Escolher a tarefa de ${amount} de ${title}`)}">Escolher tarefa</button></div>`;
}

function retroNotice(retro) {
  return `<section class="card" aria-label="Retrospectiva pronta"><strong>Retrospectiva pronta</strong>
    <span>${escape(`${plural(retro.entregas, 'entrega', 'entregas')} em ${plural(retro.dias, 'dia', 'dias')}`)}</span>
    <div><button class="small" data-action="retro-copy" title="${escape(`Copiar ${hours.RETRO_COMMAND} para colar num chat`)}">Copiar comando</button>
    <button class="small" data-action="retro-later" title="Mostrar de novo amanhã">Depois</button></div></section>`;
}

function subagentList(chat, key, title, now) {
  const items = chat.subagentes || [];
  if (!items.length) return '';
  const active = agora.workingSubagents(chat);
  const count = plural(items.length, 'subagente', 'subagentes')
    + (active && active < items.length ? ` · ${active} trabalhando` : '');
  const rows = items.map((item) => {
    const view = agora.describeSubagent(item, now);
    return `<li title="${escape(`${view.title}\n${view.detail}`)}"><span class="status" aria-hidden="true">${view.symbol}</span><span
      class="name">${escape(view.title)}</span><span class="detail">${escape(view.detail)}</span></li>`;
  }).join('');
  return `<details class="subagents" data-chat="${escape(key)}"><summary data-key="${escape(key)}" data-action="subagents"
    aria-label="${escape(`${count} de ${title}`)}">${escape(count)}</summary><ul>${rows}</ul></details>`;
}

function page() {
  const nonce = randomBytes(16).toString('hex');
  return `<!DOCTYPE html><html lang="pt-BR"><head><meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}'">
  <style nonce="${nonce}">
    body { margin: 0; padding: 4px 8px; color: var(--vscode-sideBar-foreground); font-family: var(--vscode-font-family); }
    .chat { position: relative; }
    button { color: inherit; font: inherit; background: transparent; border: 0; cursor: pointer; }
    button:focus-visible, summary:focus-visible { outline: 1px solid var(--vscode-focusBorder); outline-offset: -1px; }
    .conversation { width: 100%; min-width: 0; padding: 5px 7px; text-align: left; border-radius: 4px; }
    .conversation:disabled { cursor: default; }
    .conversation:not(:disabled):hover, .tools button:hover { background: var(--vscode-list-hoverBackground); }
    .title, .detail { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .title { font-size: .96em; font-weight: 600; line-height: 1.35; }
    .detail { font-size: .94em; color: var(--vscode-descriptionForeground); margin-top: 2px; }
    .status { display: inline-block; width: 1.2em; font-size: 1.25em; line-height: 1; }
    .unread { color: var(--vscode-charts-orange, #d18616); }
    .tools { position: absolute; right: 2px; bottom: 3px; opacity: 0; }
    .tools button { min-width: 21px; padding: 1px 3px; border-radius: 4px; }
    .chat:hover .tools, .chat:focus-within .tools { opacity: 1; background: var(--vscode-sideBar-background); }
    .chat:hover .detail, .chat:focus-within .detail { padding-right: 23px; }
    .chat:hover:has(.actions) .detail, .chat:focus-within:has(.actions) .detail { padding-right: 44px; }
    #removed { padding: 0; text-align: left; }
    #removed:hover { text-decoration: underline; }
    button.small { padding: 2px 8px; border-radius: 3px; font-size: .9em; white-space: nowrap;
      color: var(--vscode-button-secondaryForeground); background: var(--vscode-button-secondaryBackground); }
    button.small:hover { background: var(--vscode-button-secondaryHoverBackground); }
    .loose { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 8px; margin: 0 7px 6px 21px; font-size: .94em; }
    #older[open] { margin-bottom: 8px; padding-bottom: 4px; border-bottom: 1px solid var(--vscode-widget-border, var(--vscode-contrastBorder, transparent)); }
    .card { margin: 4px 0 8px; padding: 7px 9px; border-radius: 4px; border: 1px solid var(--vscode-widget-border, var(--vscode-contrastBorder, transparent));
      background: var(--vscode-editorWidget-background); }
    .card strong, .card span { display: block; }
    .card span { margin: 1px 0 6px; font-size: .94em; color: var(--vscode-descriptionForeground); }
    .card div { display: flex; flex-wrap: wrap; gap: 6px; }
    summary, .notice { margin: 6px 7px; color: var(--vscode-descriptionForeground); }
    summary { cursor: pointer; }
    .subagents { margin: 0 7px 4px 21px; font-size: .94em; }
    .subagents summary { margin: 0; }
    .subagents ul { margin: 2px 0 0; padding: 0; list-style: none; }
    .subagents li { position: relative; padding: 2px 0 2px 1.5em; }
    .subagents li .status { position: absolute; left: 0; font-size: 1.1em; }
    .subagents .name { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .subagents .detail { margin-top: 0; }
  </style></head><body>
  <div id="notices"></div>
  <details id="older" hidden><summary></summary><div></div></details>
  <main aria-label="Conversas"><p class="notice">Carregando conversas…</p></main>
  <details id="archive" hidden><summary>Arquivados</summary><div></div></details>
  <p class="notice" id="hidden-count" hidden></p>
  <button class="notice" id="removed" data-action="restore" title="Escolher conversas para restaurar" hidden></button>
  <script nonce="${nonce}">
    const vscode = acquireVsCodeApi();
    const main = document.querySelector('main');
    const archive = document.getElementById('archive');
    const archivedRows = archive.querySelector('div');
    const notices = document.getElementById('notices');
    const older = document.getElementById('older');
    const hidden = document.getElementById('hidden-count');
    const removed = document.getElementById('removed');
    const removeButtons = () => [...document.querySelectorAll('.remove')];
    archive.open = Boolean(vscode.getState()?.archiveOpen);
    older.open = Boolean(vscode.getState()?.olderOpen);
    // Seções de subagentes abertas: a lista é refeita a cada atualização, e só o estado guardado as mantém assim.
    let opened = vscode.getState()?.opened || [];
    const save = () => vscode.setState({ archiveOpen: archive.open, olderOpen: older.open, opened });
    const reopen = () => document.querySelectorAll('.subagents').forEach((item) => { item.open = opened.includes(item.dataset.chat); });
    archive.addEventListener('toggle', save);
    older.addEventListener('toggle', save);
    document.addEventListener('click', (event) => {
      const section = event.target.closest('.subagents > summary')?.parentElement;
      if (!section) return;
      const key = section.dataset.chat;
      opened = opened.filter((item) => item !== key);
      if (!section.open) opened = [...opened, key].slice(-50); // no clique, o estado ainda é o anterior
      save();
    });
    let previous = {};
    window.addEventListener('message', ({ data }) => {
      const focused = document.activeElement?.dataset;
      const position = removeButtons().indexOf(document.activeElement);
      if (previous.recent !== data.recent) main.innerHTML = data.recent;
      if (previous.archived !== data.archived) archivedRows.innerHTML = data.archived;
      if (previous.notices !== data.notices) notices.innerHTML = data.notices || '';
      if (previous.older !== data.older) older.querySelector('div').innerHTML = data.older || '';
      older.hidden = !data.older;
      older.querySelector('summary').textContent = data.olderLabel || '';
      reopen();
      archive.hidden = !data.archived;
      archive.querySelector('summary').textContent = 'Arquivados (' + data.archivedCount + ')';
      hidden.textContent = data.hidden === 1 ? '1 chamado oculto' : data.hidden + ' chamados ocultos';
      hidden.hidden = !data.hidden;
      removed.textContent = (data.removed === 1 ? '1 conversa removida' : data.removed + ' conversas removidas') + ' · Restaurar';
      removed.hidden = !data.removed;
      previous = data;
      if (focused?.key && document.activeElement === document.body) {
        const rest = removeButtons();
        const same = [...document.querySelectorAll('[data-key][data-action]')].find((button) =>
          button.dataset.key === focused.key && button.dataset.action === focused.action);
        // Linha removida: o foco segue para a vizinha, ou para Restaurar quando era a última.
        (same || (position >= 0 && (rest[Math.min(position, rest.length - 1)] || removed)))?.focus?.({ preventScroll: true });
      }
    });
    document.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-action]');
      if (button) vscode.postMessage({ key: button.dataset.key, action: button.dataset.action });
    });
    vscode.postMessage({ action: 'ready' });
  </script></body></html>`;
}

module.exports = { page, chatRow, conversationLabel, retroNotice };
