'use strict';

const { randomBytes } = require('node:crypto');
const agora = require('./agora');

function escape(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function conversationLabel(chat) {
  const raw = agora.clip(chat.titulo_chat, Infinity);
  const reference = /^(?:\$\d+(?:@[\w-]+)?\s+)?@\d+(?=\s|$)\s*/;
  const withoutReference = raw.replace(reference, '');
  const code = String(chat.demanda ?? '');
  const title = (reference.test(raw) && code && withoutReference.startsWith(code + ' ')
    ? withoutReference.slice(code.length + 1) : withoutReference)
    || agora.clip(chat.titulo, Infinity) || 'Conversa sem título';
  const agent = [agora.agentName(chat.agente), chat.agente_rotulo || (chat.agente_id && `$${chat.agente_id}`)];
  const task = chat.numero ? `@${chat.numero}` : 'Sem tarefa';
  return { title, detail: [...agent.filter(Boolean), '·', task].join(' ') };
}

function chatRow(chat, key, { now, seen, scheme, hasCentral }) {
  const view = agora.describe(chat, now, seen);
  const { title, detail } = conversationLabel(chat);
  const status = view.unread ? 'conclusão ainda não aberta' : view.description.split(' · ')[0];
  const symbol = chat.estado === 'trabalhando' ? '⟳'
    : chat.estado === 'aguardando' ? '◷' : '✓';
  const uri = agora.conversationUri(chat, scheme);
  const canOpen = uri || view.task;
  const hasActions = (view.task && uri) || (hasCentral && agora.demandNumber(chat));
  return `<div class="chat">
    <button class="conversation" data-key="${escape(key)}" data-action="open" title="${escape(view.tooltip)}"
      aria-label="${escape(`${title}. ${detail}. ${status}`)}"${canOpen ? '' : ' disabled'}>
      <span class="title">${escape(title)}</span>
      <span class="detail"><span class="status${view.unread ? ' unread' : ''}" aria-hidden="true">${symbol}</span>${escape(detail)}</span>
    </button>
    ${hasActions ? `<button class="actions" data-key="${escape(key)}" data-action="actions" aria-label="Ações de ${escape(title)}">⋯</button>` : ''}
  </div>`;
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
    .conversation:not(:disabled):hover, .actions:hover { background: var(--vscode-list-hoverBackground); }
    .title, .detail { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .title { font-size: .96em; font-weight: 600; line-height: 1.35; }
    .detail { font-size: .94em; color: var(--vscode-descriptionForeground); margin-top: 2px; }
    .status { display: inline-block; width: 1.2em; font-size: 1.25em; line-height: 1; }
    .unread { color: var(--vscode-charts-orange, #d18616); }
    .actions { position: absolute; right: 2px; bottom: 3px; opacity: 0; }
    .chat:hover .actions, .chat:focus-within .actions { opacity: 1; background: var(--vscode-sideBar-background); }
    .chat:hover:has(.actions) .detail, .chat:focus-within:has(.actions) .detail { padding-right: 21px; }
    summary, .notice { margin: 6px 7px; color: var(--vscode-descriptionForeground); }
    summary { cursor: pointer; }
  </style></head><body>
  <main aria-label="Conversas"><p class="notice">Carregando conversas…</p></main>
  <details hidden><summary>Arquivados</summary><div></div></details>
  <p class="notice" id="hidden-count" hidden></p>
  <script nonce="${nonce}">
    const vscode = acquireVsCodeApi();
    const main = document.querySelector('main');
    const archive = document.querySelector('details');
    const archivedRows = archive.querySelector('div');
    const hidden = document.getElementById('hidden-count');
    archive.open = Boolean(vscode.getState()?.archiveOpen);
    archive.addEventListener('toggle', () => vscode.setState({ archiveOpen: archive.open }));
    let previous = {};
    window.addEventListener('message', ({ data }) => {
      const focused = document.activeElement?.dataset;
      if (previous.recent !== data.recent) main.innerHTML = data.recent;
      if (previous.archived !== data.archived) archivedRows.innerHTML = data.archived;
      archive.hidden = !data.archived;
      archive.querySelector('summary').textContent = 'Arquivados (' + data.archivedCount + ')';
      hidden.textContent = data.hidden === 1 ? '1 chamado oculto' : data.hidden + ' chamados ocultos';
      hidden.hidden = !data.hidden;
      previous = data;
      if (focused?.key && document.activeElement === document.body) {
        [...document.querySelectorAll('button[data-key]')].find((button) =>
          button.dataset.key === focused.key && button.dataset.action === focused.action)?.focus({ preventScroll: true });
      }
    });
    document.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-key]');
      if (button) vscode.postMessage({ key: button.dataset.key, action: button.dataset.action });
    });
    vscode.postMessage({ action: 'ready' });
  </script></body></html>`;
}

module.exports = { page, chatRow, conversationLabel };
