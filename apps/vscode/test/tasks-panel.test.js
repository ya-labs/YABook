'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { createTasksPanel, allowedLink, allowedPlace, frameHtml, VIEW } = require('../lib/tasks-panel');

function host(saved = {}, answer = () => undefined, focused = () => true) {
  const made = [], opened = [], copied = [], warned = [], sent = [];
  let serializer;
  const panel = () => {
    const item = { disposed: false, revealed: 0, webview: { html: '', onDidReceiveMessage: (fn) => { item.message = fn; }, postMessage: async (data) => {
      if (data.tipo !== 'foco') return sent.push(data);
      if (focused() !== undefined) await item.message({ yabook: 1, tipo: 'foco', id: data.id, sim: focused() });
    } },
      reveal: () => { item.revealed += 1; }, onDidDispose: (fn) => { item.close = fn; }, dispose: () => { item.disposed = true; } };
    return item;
  };
  const vscode = {
    ViewColumn: { Active: -1, One: 1 }, Uri: { parse: (value) => value, joinPath: (...parts) => parts.join('/') },
    env: { openExternal: async (url) => opened.push(url), clipboard: { writeText: async (text) => copied.push(text) } },
    window: { createWebviewPanel: (view, title, column, options) => { const item = panel(); Object.assign(item, { view, options, column }); made.push(item); return item; },
      showWarningMessage: async (text) => { warned.push(text); return answer(text); }, registerWebviewPanelSerializer: (_, value) => { serializer = value; return {}; } },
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
  const reply = (sim) => new Promise((done) => { const look = () => { const last = at.sent.at(-1); return last.tipo === 'pendente' ? done(item.message({ yabook: 1, tipo: 'pendente', id: last.id, sim })) : setTimeout(look, 5); }; look(); });
  await Promise.all([tasks.open(), reply(true)]);
  assert.equal(item.webview.html, before);  // texto não salvo e sem o sim: fica como está
  assert.equal(at.warned.length, 1);
  at.sent.length = 0;
  await Promise.all([tasks.reload(), reply(false)]);
  assert.match(item.webview.html, /8765\/#quadro"/);
  item.close();
  assert.equal(tasks.isOpen(), false);
  board = undefined;
  await tasks.open();
  assert.match(at.made[1].webview.html, /não abriu/);
});

test('quadro de versão anterior não é recarregado por um pedido de card', async () => {
  const at = host(), tasks = createTasksPanel(at.vscode, at.context, async () => ({ port: 8765, started: false }), undefined, 60);
  await tasks.open();
  const before = at.made[0].webview.html;
  await tasks.open();
  await tasks.open('?tarefa=x');
  await tasks.reload();
  assert.equal(at.made[0].webview.html, before);
  assert.deepEqual([at.sent, at.warned.length], [[], 2]);
});

test('aba fechada durante a pergunta não gera erro', async () => {
  let tasks;
  const at = host({}, () => { at.made[0].close(); return 'Recarregar'; });
  tasks = createTasksPanel(at.vscode, at.context, async () => ({ port: 8765 }), undefined, 60);
  await tasks.open();
  await tasks.reload();
  assert.equal(tasks.isOpen(), false);
});

const settle = () => new Promise((done) => setTimeout(done, 400));

test('aba em janela que não aparece volta para a principal, no card pedido', async () => {
  for (const focused of [false, undefined]) {  // sem foco, ou a página nem responde
    const at = host({}, (text) => (/já está aberto/.test(text) ? 'Trazer para cá' : 'Recarregar'), () => focused);
    const tasks = createTasksPanel(at.vscode, at.context, async () => ({ port: 8765 }), undefined, 60);
    await tasks.open();
    await at.made[0].message({ yabook: 1, tipo: 'tela', caminho: '#prazos' });
    await tasks.open('?tarefa=x');
    await settle();
    assert.deepEqual([at.made.length, at.made[0].disposed, at.made[1].column, tasks.isOpen()], [2, true, 1, true]);
    assert.match(at.made[1].webview.html, /8765\/\?tarefa=x"/);
    at.made[0].close();  // o aviso de fechamento da antiga chega depois
    assert.equal(tasks.isOpen(), true);
  }
});

test('aba à vista não pergunta nada, e recusar não desliga o aviso', async () => {
  const seen = host(), one = createTasksPanel(seen.vscode, seen.context, async () => ({ port: 8765 }), undefined, 60);
  await one.open(); await one.open(); await settle();
  assert.deepEqual([seen.made.length, seen.warned], [1, []]);
  const at = host({}, () => undefined, () => false);
  const tasks = createTasksPanel(at.vscode, at.context, async () => ({ port: 8765 }), undefined, 60);
  await tasks.open();
  for (const times of [1, 2]) {
    await tasks.open(); await settle();
    assert.deepEqual([at.made.length, at.made[0].disposed, at.warned.length], [1, false, times]);
  }
});

test('texto não salvo na janela escondida só se perde com o sim', async () => {
  const at = host({}, (text) => (/já está aberto/.test(text) ? 'Trazer para cá' : undefined), () => false);
  const tasks = createTasksPanel(at.vscode, at.context, async () => ({ port: 8765 }), undefined, 60);
  await tasks.open(); await tasks.open(); await settle();
  assert.match(at.warned[1], /não foi salvo/);
  assert.deepEqual([at.made.length, at.made[0].disposed, tasks.isOpen()], [1, false, true]);
});

test('a página diz se recebeu o foco', async () => {
  const code = frameHtml(8765, '', 'abc').match(/<script nonce="abc">([\s\S]*)<\/script>/)[1];
  for (const focus of [true, false]) {
    const sent = [], inner = [], on = {};
    let now = 0;
    const frame = { focus() {}, contentWindow: { postMessage: (data) => inner.push(data) } };
    vm.runInNewContext(code, { acquireVsCodeApi: () => ({ postMessage: (data) => sent.push({ ...data }) }), Date: { now: () => (now += 400) }, setTimeout: (fn) => fn(),
      document: { getElementById: () => frame, hasFocus: () => focus }, window: { origin: 'vscode-webview://a', addEventListener: (name, fn) => { on[name] = fn; } } });
    on.message({ data: { yabook: 1, tipo: 'foco', id: 7 }, origin: 'https://fora.com', source: {} });
    on.message({ data: { yabook: 1, tipo: 'foco', id: 7 }, origin: 'vscode-webview://a', source: {} });
    on.message({ data: { yabook: 1, tipo: 'abrir' }, origin: 'vscode-webview://a', source: {} });
    assert.deepEqual([sent, inner.length], [[{ yabook: 1, tipo: 'foco', id: 7, sim: focus }], 1]);
  }
});

test('copia, abre link e avisa pela extensão', async () => {
  const at = host();
  const own = [];
  await createTasksPanel(at.vscode, at.context, async () => ({ port: 1 }), async (uri) => own.push(uri)).open();
  const { message } = at.made[0];
  await message({ yabook: 1, tipo: 'copiar', id: 3, texto: 'olá' });
  await message({ yabook: 1, tipo: 'link', url: 'https://github.com/x' });
  await message({ yabook: 1, tipo: 'link', url: 'vscode://yalabs.yabook/conversa?id=1' });
  assert.deepEqual(own, ['vscode://yalabs.yabook/conversa?id=1']);  // sem passar pela pergunta do VS Code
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
  const sent = [], on = {}, opened = [], state = { now: 1000, dirty: false, card: '' };
  const parent = { postMessage: (data, to) => sent.push([data, to]) };
  class Element { constructor(id) { Object.assign(this, { id, tagName: 'BUTTON', textContent: id }); } getAttribute() { return ''; } closest() { return null; } getBoundingClientRect() { return { left: 1, top: 1 }; } }
  class Event { constructor(type) { this.type = type; } }
  const fire = (name, event) => (on[name] || []).forEach((fn) => fn(event));
  const window = { parent, addEventListener: (name, fn) => { (on[name] ||= []).push(fn); }, dispatchEvent: (event) => fire(event.type, event), confirm: 'do navegador' };
  const location = { ancestorOrigins: owner ? [owner] : [], origin: 'http://127.0.0.1:8765', hash: '#quadro', href: '' };
  vm.runInNewContext(code, { window, location, navigator: {}, document: { addEventListener() {} }, Element, Event, setTimeout, clearTimeout, URLSearchParams, Map, Set, Promise, Error, Object, String, Boolean,
    Date: { now: () => state.now }, openTask: (id) => opened.push(id), cardOpen: (id) => id === state.card, unapplied: () => state.dirty });
  return { window, sent, on, fire, opened, location, parent, Element, state };
}

test('no navegador, a ponte não muda nada', () => {
  for (const owner of ['', 'http://127.0.0.1:8765']) {
    const at = page(owner);
    assert.deepEqual([at.window.confirm, Object.keys(at.on), at.sent], ['do navegador', [], []]);
  }
});

test('só confirma quem clica de novo no mesmo lugar, com tempo de ler', () => {
  const at = page('vscode-webview://abc');
  const ask = (wait, name, id, text = 'Descartar?') => { at.state.now += wait; at.fire(name, { target: new at.Element(id) }); return at.window.confirm(text); };
  assert.deepEqual([ask(0, 'click', 'a'), ask(200, 'click', 'a'), ask(200, 'click', 'a')], [false, false, false]);  // clique duplo ou Enter preso
  assert.equal(ask(1000, 'click', 'b'), false);  // outro botão
  assert.equal(ask(1000, 'click', 'b'), true);
  assert.equal(ask(1000, 'click', 'b'), false);  // cada pedido tem o seu sim
  assert.deepEqual([ask(1000, 'keydown', 'c'), ask(1000, 'keydown', 'c')], [false, false]);  // Esc nunca descarta
  ask(1000, 'click', 'e');
  at.fire('click', { target: new at.Element('outra anotação') });  // foi a outro lugar e voltou a um botão igual
  assert.equal(ask(1000, 'click', 'e'), false);
  ask(1000, 'click', 'd');
  at.fire('input', {});  // voltou a digitar
  assert.equal(ask(1000, 'click', 'd'), false);
});

test('só a extensão manda abrir, e o texto não salvo fica', () => {
  const owner = 'vscode-webview://abc', at = page(owner);
  const order = (caminho, extra) => at.fire('message', { source: at.parent, origin: owner, data: { yabook: 1, tipo: 'abrir', caminho }, ...extra });
  at.state.card = 'aberto';
  order('?tarefa=a'); order('?tarefa=aberto'); order('?tarefa=b', { origin: 'http://127.0.0.1:9' }); order('?tarefa=c', { source: {} });
  order('javascript:alert(1)');
  assert.deepEqual([at.opened, at.location.href], [['a'], '']);
  const key = (key, more = {}) => { let stopped = false; at.fire('keydown', { key, ctrlKey: true, getModifierState: () => false, preventDefault: () => { stopped = true; }, ...more }); return stopped; };
  assert.deepEqual([key('p'), key('c'), key('v'), key('a', { ctrlKey: false }), key('F1', { ctrlKey: false }), key('w', { defaultPrevented: true })], [true, false, false, false, true, false]);
  at.state.dirty = true;
  at.sent.length = 0;
  key('w'); order('?calibracao=1#ficha');
  assert.deepEqual([at.sent.map(([data]) => data.tipo), at.location.href], [['aviso', 'aviso'], '']);
  at.state.dirty = false;
  order('?calibracao=1#ficha');
  assert.equal(at.location.href, 'http://127.0.0.1:8765/?calibracao=1#ficha');
});

test('pedido de outro card pela extensão não vale como confirmação', () => {
  const owner = 'vscode-webview://abc', at = page(owner), answers = [];
  const order = (id) => { at.state.now += 1000; at.fire('message', { source: at.parent, origin: owner, data: { yabook: 1, tipo: 'abrir', caminho: '?tarefa=' + id } }); };
  at.opened.push = () => answers.push(at.window.confirm('Descartar?'));
  at.fire('click', { target: new at.Element('a') });
  order('b'); order('c'); order('c');
  assert.deepEqual(answers, [false, false, true]);
});
