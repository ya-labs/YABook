'use strict';

const { randomBytes } = require('crypto');

const labels = {
  id: 'Identificador', kind: 'Tipo', state: 'Estado', scope: 'Escopo', revision: 'Revisão',
  title: 'Título', content: 'Conteúdo', summary: 'Resumo', application: 'Aplicação',
  conditions: 'Condições e limites', evidence: 'Evidências', triggers: 'Quando consultar',
  origin: 'Origem', objective: 'Objetivo', outcome: 'Resultado', validation: 'Validação',
  candidates: 'Novidades', skipped_sources: 'Fontes ignoradas',
  modificacoesLocais: 'Alterações locais', commitsNaoPublicados: 'Commits a publicar',
};
const primary = ['summary', 'content', 'objective', 'application', 'conditions', 'outcome', 'validation', 'evidence'];

function escape(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function render(value) {
  if (Array.isArray(value)) {
    return value.length ? '<ul>' + value.map((item) => '<li>' + render(item) + '</li>').join('') + '</ul>'
      : '<p>Nenhum registro.</p>';
  }
  if (value && typeof value === 'object') {
    return '<dl>' + Object.entries(value).filter(([, item]) => item != null && item !== '').map(([key, item]) =>
      '<dt>' + escape(labels[key] || key.replaceAll('_', ' ')) + '</dt><dd>' + render(item) + '</dd>').join('') + '</dl>';
  }
  return '<p>' + escape(value == null ? 'Indisponível' : typeof value === 'boolean' ? (value ? 'Sim' : 'Não') : value) + '</p>';
}

function memoryHtml(title, value, tasks = [], nonce = '') {
  const record = value?.title && !Array.isArray(value);
  const fields = record ? Object.fromEntries(Object.entries(value).filter(([key]) => key !== 'title')) : null;
  const main = record ? primary.filter((key) => fields[key]).map((key) =>
    '<section><h2>' + labels[key] + '</h2>' + render(fields[key]) + '</section>').join('') : '';
  const metadata = record ? '<details><summary>Detalhes do registro</summary>' +
    render(Object.fromEntries(Object.entries(fields).filter(([key]) => !primary.includes(key)))) + '</details>' : render(value);
  const origins = tasks.length ? '<section><h2>Tarefas de origem</h2><ul>' + tasks.map((task, index) =>
    '<li><button data-task="' + index + '">' + escape([task.numero && '@' + task.numero, task.titulo].filter(Boolean).join(' · ')) +
    '</button></li>').join('') + '</ul></section>' : '';
  return `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${nonce}'">
<style>
body{max-width:820px;margin:36px auto;padding:0 24px;color:var(--vscode-editor-foreground);font:var(--vscode-font-size) var(--vscode-font-family);line-height:1.55}
h1{font-size:1.8em}h2{font-size:1.15em}section,details{padding:12px 16px;margin:12px 0;background:var(--vscode-sideBar-background);border-radius:6px}
p{white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0}dt{font-weight:600;margin-top:.5em}dd{margin-inline-start:12px}
button{font:inherit;color:var(--vscode-textLink-foreground);background:none;border:0;cursor:pointer;text-align:left;text-decoration:underline}
summary{cursor:pointer}li+li{margin-top:6px}
</style></head><body><h1>${escape(value?.title || title)}</h1>${main}${origins}${metadata}
<script nonce="${nonce}">const vscode=acquireVsCodeApi();document.addEventListener('click',event=>{const button=event.target.closest('[data-task]');if(button)vscode.postMessage({index:Number(button.dataset.task)});});</script></body></html>`;
}

function createMemoryPanel(vscode, context, openTask) {
  let panel;
  let currentTasks = [];
  return (title, value, tasks = []) => {
    if (!panel) {
      panel = vscode.window.createWebviewPanel('yabook.memoria.leitura', 'YABook', vscode.ViewColumn.Active,
        { enableScripts: true, localResourceRoots: [] });
      context.subscriptions.push(panel);
      panel.webview.onDidReceiveMessage(({ index }) => {
        if (Number.isSafeInteger(index) && currentTasks[index]?.id) return openTask(currentTasks[index].id);
      }, undefined, context.subscriptions);
      panel.onDidDispose(() => { panel = undefined; currentTasks = []; }, undefined, context.subscriptions);
    }
    currentTasks = tasks;
    panel.title = 'YABook · ' + (value?.title || title);
    panel.webview.html = memoryHtml(title, value, tasks, randomBytes(18).toString('base64'));
    panel.reveal(vscode.ViewColumn.Active);
  };
}

module.exports = { createMemoryPanel, memoryHtml };
