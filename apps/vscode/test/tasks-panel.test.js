'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { createTasksPanel, allowedLink, allowedPlace, frameHtml, VIEW } = require('../lib/tasks-panel');

function host(saved = {}) {
  const made = [], opened = [], copied = [], warned = [], sent = [];
  let serializer;
  const panel = () => {
    const item = { disposed: false, revealed: 0, webview: { html: '', onDidReceiveMessage: (fn) => { item.message = fn; }, postMessage: async (data) => sent.push(data) },
      reveal: () => { item.revealed += 1; }, onDidDispose: (fn) => { item.close = fn; }, dispose: () => { item.disposed = true; } };
    return item;
  };
  const vscode = {
    ViewColumn: { Active: -1 }, Uri: { parse: (value) => value, joinPath: (...parts) => parts.join('/') },
    env: { openExternal: async (url) => opened.push(url), clipboard: { writeText: async (text) => copied.push(text) } },
    window: { createWebviewPanel: (view, title, column, options) => { const item = panel(); Object.assign(item, { view, options }); made.push(item); return item; },
      showWarningMessage: (text) => { warned.push(text); }, registerWebviewPanelSerializer: (_, value) => { serializer = value; return {}; } },
  };
  const context = { subscriptions: [], extensionUri: '/ext', globalState: { get: (key, other) => saved[key] ?? other, update: async (key, value) => { saved[key] = value; } } };
  return { vscode, context, made, opened, copied, warned, sent, saved, panel, restore: (...args) => serializer.deserializeWebviewPanel(...args) };
}

test('só abre fora a web e as conversas, nunca comando nem arquivo', () => {
  for (const url of ['https://github.com/x', 'http://127.0.0.1:8765/a', 'claude://x', 'vscode://yalabs.yabook/conversa?id=1', 'vscode://anthropic.claude-code/open?session=1']) assert.ok(allowedLink(url), url);
  for (const url of ['command:x', 'file:///etc/passwd', 'javascript:alert(1)', 'vscode://outra.extensao/x', 'vscode://file/etc/passwd', '', null]) assert.ok(!allowedLink(url), String(url));
});

test('a aba só embute o quadro local, no lugar pedido', () => {
  assert.equal(allowedPlace('?tarefa=a-1&b=2#quadro'), '?tarefa=a-1&b=2#quadro');
  for (const place of ['//fora.com', '/x', '?a="><script>', '#a b', 5, undefined]) assert.equal(allowedPlace(place), '');
  const html = frameHtml(8765, '#prazos', 'abc');
  assert.match(html, /frame-src http:\/\/127\.0\.0\.1:8765;/);
  assert.match(html, /src="http:\/\/127\.0\.0\.1:8765\/#prazos"/);
});

test('abre uma aba só, volta à última tela e leva o card pedido sem recarregar', async () => {
  const at = host({ 'yabook.tasks.tela': '#prazos' });
  let board = { port: 8765, started: true };
  const tasks = createTasksPanel(at.vscode, at.context, async () => board);
  await tasks.open();
  const [item] = at.made;
  assert.equal(item.view, VIEW);
  assert.equal(item.options.retainContextWhenHidden, true);
  assert.match(item.webview.html, /8765\/#prazos"/);
  await item.message({ yabook: 1, tipo: 'tela', caminho: '#quadro' });
  assert.equal(at.saved['yabook.tasks.tela'], '#quadro');
  board = { port: 8765, started: false };
  const before = item.webview.html;
  await tasks.open('?tarefa=x');
  assert.deepEqual([at.made.length, item.revealed, item.webview.html === before], [1, 1, true]);
  assert.deepEqual(at.sent, [{ yabook: 1, tipo: 'abrir', caminho: '?tarefa=x' }]);
  board = { port: 8765, started: true };  // o quadro tinha caído: a página antiga não vale mais
  await tasks.open();
  assert.match(item.webview.html, /8765\/#quadro"/);
  item.close();
  assert.equal(tasks.isOpen(), false);
  board = undefined;
  await tasks.open();
  assert.match(at.made[1].webview.html, /não abriu/);
});

test('copia, abre link e avisa pela extensão', async () => {
  const at = host();
  await createTasksPanel(at.vscode, at.context, async () => ({ port: 1 })).open();
  const { message } = at.made[0];
  await message({ yabook: 1, tipo: 'copiar', id: 3, texto: 'olá' });
  await message({ yabook: 1, tipo: 'link', url: 'https://github.com/x' });
  await message({ yabook: 1, tipo: 'link', url: 'command:apagar' });
  await message({ yabook: 1, tipo: 'aviso', texto: 'Descartar?' });
  await message({ tipo: 'link', url: 'https://sem-marca' });
  assert.deepEqual([at.copied, at.opened, at.warned.length], [['olá'], ['https://github.com/x'], 2]);
  assert.deepEqual(at.sent, [{ yabook: 1, tipo: 'copiado', id: 3, ok: true }]);
});

test('ao recarregar o VS Code, a aba volta na mesma tela', async () => {
  const at = host(), tasks = createTasksPanel(at.vscode, at.context, async () => ({ port: 8765 }));
  const item = at.panel();
  await at.restore(item, { caminho: '#decisoes' });
  assert.match(item.webview.html, /8765\/#decisoes"/);
  assert.equal(tasks.isOpen(), true);
});

function page(owner) {
  const code = fs.readFileSync(path.join(__dirname, '../../../skills/yabook/scripts/tasks_runtime/site/vscode.js'), 'utf8');
  const sent = [], on = {}, opened = [];
  const parent = { postMessage: (data, to) => sent.push([data, to]) };
  class Element {}
  const window = { parent, addEventListener: (name, fn) => { on[name] = fn; }, confirm: 'do navegador' };
  const location = { ancestorOrigins: owner ? [owner] : [], origin: 'http://127.0.0.1:8765', hash: '#quadro', href: '' };
  vm.runInNewContext(code, { window, location, navigator: {}, document: { addEventListener() {} }, Element, setTimeout, clearTimeout, URLSearchParams, Map, Set, Promise, Error, Date, Object, String,
    openTask: (id) => opened.push(id) });
  return { window, sent, on, opened, location, parent, Element };
}

test('no navegador, a ponte não muda nada', () => {
  for (const owner of ['', 'http://127.0.0.1:8765']) {
    const at = page(owner);
    assert.deepEqual([at.window.confirm, Object.keys(at.on), at.sent], ['do navegador', [], []]);
  }
});

test('na aba, repetir o clique confirma, e só a extensão manda abrir', () => {
  const owner = 'vscode-webview://abc', at = page(owner);
  assert.deepEqual([at.window.confirm('Descartar?'), at.window.confirm('Outra?'), at.window.confirm('Outra?'), at.window.confirm('Outra?')], [false, false, true, false]);
  const order = (caminho, extra) => at.on.message({ source: at.parent, origin: owner, data: { yabook: 1, tipo: 'abrir', caminho }, ...extra });
  order('?tarefa=a'); order('?tarefa=b', { origin: 'http://127.0.0.1:9' }); order('?tarefa=c', { source: {} });
  order('javascript:alert(1)');
  assert.deepEqual([at.opened, at.location.href], [['a'], '']);
  const key = (key, more = {}) => { let stopped = false; at.on.keydown({ key, ctrlKey: true, getModifierState: () => false, preventDefault: () => { stopped = true; }, ...more }); return stopped; };
  assert.deepEqual([key('p'), key('c'), key('v'), key('a', { ctrlKey: false }), key('F1', { ctrlKey: false }), key('w', { defaultPrevented: true })], [true, false, false, false, true, false]);
});
