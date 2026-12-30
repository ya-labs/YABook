'use strict';

// O Tasks numa aba do VS Code (#1229): a mesma página do navegador, servida pelo quadro local, dentro de um quadro (iframe).
const { randomBytes } = require('crypto');

const VIEW = 'yabook.tasks.aba';
const PLACE = 'yabook.tasks.tela';
const EXTENSIONS = ['yalabs.yabook', 'anthropic.claude-code', 'openai.chatgpt'];

// Endereços que a página pode pedir para abrir fora: a web e as conversas; nunca comando nem arquivo.
function allowedLink(value) {
  let url;
  try { url = new URL(value); } catch { return false; }
  if (['http:', 'https:', 'claude:'].includes(url.protocol)) return true;
  return ['vscode:', 'vscode-insiders:'].includes(url.protocol) && EXTENSIONS.includes(url.host.toLowerCase());
}

function allowedPlace(value) {
  return typeof value === 'string' && /^(?:[?#][\w\-.~%=&/?#:]*)?$/.test(value) && value.length < 1000 ? value : '';
}

const STYLE = `html,body{height:100%;margin:0;padding:0;overflow:hidden;background:var(--vscode-editor-background);color:var(--vscode-foreground);
font:var(--vscode-font-size) var(--vscode-font-family)}iframe{display:block;width:100%;height:100%;border:0}main{padding:32px}`;

function noticeHtml(text) {
  return `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'"><style>${STYLE}</style></head>
<body><main role="status">${text}</main></body></html>`;
}

function frameHtml(port, place, nonce) {
  const origin = `http://127.0.0.1:${Number(port)}`;
  return `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; frame-src ${origin}; style-src 'unsafe-inline'; script-src 'nonce-${nonce}'">
<style>${STYLE}</style></head><body>
<iframe id="tasks" title="YABook Tasks" allow="clipboard-read; clipboard-write" src="${origin}/${allowedPlace(place).replace(/&/g, '&amp;')}"></iframe>
<script nonce="${nonce}">
const vscode = acquireVsCodeApi(), frame = document.getElementById('tasks'), origin = '${origin}';
window.addEventListener('message', (event) => {
  const data = event.data;
  if (!data || data.yabook !== 1) return;
  if (event.source !== frame.contentWindow) {
    if (event.origin !== window.origin) return;
    if (data.tipo !== 'foco') return frame.contentWindow.postMessage(data, origin);
    const limit = Date.now() + 1000;
    const look = () => document.hasFocus() || Date.now() >= limit
      ? vscode.postMessage({ yabook: 1, tipo: 'foco', id: data.id, sim: document.hasFocus() }) : setTimeout(look, 50);
    look();
    return;
  }
  if (event.origin !== origin) return;
  if (data.tipo === 'tecla') {
    const key = new KeyboardEvent('keydown', { ...data.tecla, bubbles: true, cancelable: true });
    Object.defineProperty(key, 'keyCode', { value: data.tecla.keyCode });
    window.dispatchEvent(key);
    return;
  }
  if (data.tipo === 'tela') vscode.setState({ caminho: data.caminho });
  vscode.postMessage(data);
});
window.addEventListener('focus', () => frame.focus());
frame.focus();
</script></body></html>`;
}

/** `start` liga o quadro, se preciso, e devolve `{ port, started }`; sem ele no ar, nada. `own` abre um link desta extensão. `patience`: quanto espera a página responder. */
function createTasksPanel(vscode, context, start, own, patience = 4000) {
  let panel;
  let framed = false;  // a aba mostra o quadro, e não um aviso
  let alive = false;  // a página avisou que tem a ponte
  let asked = 0;
  const waiting = new Map();

  const within = (ready) => new Promise((resolve) => {
    const limit = Date.now() + patience;
    const look = () => { const value = ready(); return value !== undefined || Date.now() >= limit ? resolve(value) : setTimeout(look, 50); };
    look();
  });

  async function ask(tipo) {
    const id = ++asked;
    Promise.resolve(panel.webview.postMessage({ yabook: 1, tipo, id })).catch(() => {});  // escondida, a aba pode nunca receber
    const answer = await within(() => waiting.get(id));
    waiting.delete(id);
    return answer;
  }

  // Trocar a página apaga o que não foi salvo nela: pergunta antes. Sem resposta, trata como se houvesse.
  async function mayReplace() {
    if (!framed) return true;
    if (alive && await ask('pendente') === false) return true;
    const reload = 'Recarregar';
    return await vscode.window.showWarningMessage('YABook: recarregar o Tasks apaga o texto que ainda não foi salvo nele.', { modal: true }, reload) === reload;
  }

  async function handle(message) {
    if (!message || message.yabook !== 1) return;
    if (message.tipo === 'tela') {
      alive = true;
      await context.globalState.update(PLACE, allowedPlace(message.caminho));
    } else if (message.tipo === 'pendente' || message.tipo === 'foco') {
      waiting.set(message.id, message.sim !== false);
    } else if (message.tipo === 'link') {
      // A conversa é aberta por esta extensão: pela saída comum, o VS Code pediria permissão antes.
      if (/^vscode(?:-insiders)?:\/\/yalabs\.yabook\/conversa\?/i.test(message.url)) await own(vscode.Uri.parse(message.url));
      else if (allowedLink(message.url)) await vscode.env.openExternal(vscode.Uri.parse(message.url));
      else vscode.window.showWarningMessage('YABook: este endereço não abre a partir do Tasks.');
    } else if (message.tipo === 'copiar') {
      const target = panel;
      let ok = typeof message.texto === 'string';
      try { if (ok) await vscode.env.clipboard.writeText(message.texto); } catch { ok = false; }
      await target?.webview.postMessage({ yabook: 1, tipo: 'copiado', id: message.id, ok });
    } else if (message.tipo === 'aviso') {
      vscode.window.showWarningMessage(`YABook Tasks: ${String(message.texto).slice(0, 500)}`);
    }
  }

  async function load(place) {
    const target = panel;
    if (!target) return;  // fechada enquanto a pergunta esperava
    alive = framed = false;
    target.webview.html = noticeHtml('Abrindo o Tasks…');
    const board = await start();
    if (target !== panel) return;
    framed = Boolean(board);
    target.webview.html = board ? frameHtml(board.port, place ?? context.globalState.get(PLACE, ''), randomBytes(18).toString('base64'))
      : noticeHtml('O Tasks não abriu. Use <b>YABook: Recarregar o Tasks</b> para tentar de novo.');
  }

  function adopt(created) {
    panel = created;
    panel.webview.options = { enableScripts: true, localResourceRoots: [] };
    panel.iconPath = vscode.Uri.joinPath(context.extensionUri, 'media', 'yabook.svg');
    panel.webview.onDidReceiveMessage(handle);
    panel.onDidDispose(() => { if (panel === created) { panel = undefined; alive = framed = false; } });
  }

  // Ao reiniciar, o VS Code pode restaurar a aba numa janela separada que não aparece: mostrar a aba não basta (#1265).
  async function offerBack(place) {
    const target = panel;
    if (await ask('foco') === true || panel !== target) return;
    const back = 'Trazer para cá';
    const choice = await vscode.window.showWarningMessage('YABook: o Tasks já está aberto. Se a janela dele não apareceu, traga a aba para a janela principal.', back);
    if (choice !== back) return;
    if (panel === target) {
      if (!(await mayReplace())) return;
      if (panel === target) { panel = undefined; alive = framed = false; }
      target.dispose();
    }
    await open(place, vscode.ViewColumn.One);
  }

  async function open(suffix = '', column = vscode.ViewColumn.Active) {
    const place = allowedPlace(suffix);
    if (!panel) {
      // Escondida, a aba continua viva: o texto em edição não se perde. Fechada, libera a memória.
      adopt(vscode.window.createWebviewPanel(VIEW, 'YABook Tasks', column, { enableScripts: true, localResourceRoots: [], retainContextWhenHidden: true }));
      return load(place || undefined);
    }
    panel.reveal();
    if (!framed) return load(place || undefined);
    const board = await start();
    if (!panel || !board) return undefined;
    if (board.started) return await mayReplace() ? load(place || undefined) : undefined;
    void offerBack(place);
    if (!place) return undefined;
    if (!(await within(() => alive || undefined))) {
      vscode.window.showWarningMessage('YABook: o quadro aberto é de uma versão anterior. Salve o que estiver editando e use "YABook: Reiniciar o quadro".');
      return undefined;
    }
    await panel.webview.postMessage({ yabook: 1, tipo: 'abrir', caminho: place });
    return undefined;
  }

  if (vscode.window.registerWebviewPanelSerializer) {
    context.subscriptions.push(vscode.window.registerWebviewPanelSerializer(VIEW, {
      async deserializeWebviewPanel(restored, state) {
        if (panel) return restored.dispose();
        adopt(restored);
        return load(allowedPlace(state?.caminho) || undefined);
      },
    }));
  }
  return { open, load, mayReplace, isOpen: () => Boolean(panel), reload: async () => (!panel ? open() : await mayReplace() ? load() : undefined) };
}

module.exports = { createTasksPanel, allowedLink, allowedPlace, frameHtml, VIEW };
