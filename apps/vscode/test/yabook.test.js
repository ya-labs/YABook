'use strict';
const assert = require('node:assert/strict');
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');
const test = require('node:test');
const yabook = require('../lib/yabook');

function scripts(root) {
  fs.mkdirSync(root, { recursive: true });
  fs.writeFileSync(path.join(root, 'yabook_tasks.py'), '');
  return root;
}

test('findScripts segue configuração, sessão, plugin do Claude e cópia mais nova', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'yabook-home-'));
  assert.equal(yabook.findScripts('', [], home), null);
  const old = scripts(path.join(home, '.local/share/yabook/plugins/a/skills/yabook/scripts'));
  const recent = scripts(path.join(home, '.local/share/yabook/plugins/b/skills/yabook/scripts'));
  fs.utimesSync(path.join(old, 'yabook_tasks.py'), new Date(2020, 1, 1), new Date(2020, 1, 1));
  assert.equal(yabook.findScripts('', [], home), recent);
  const claude = scripts(path.join(home, '.local/share/yabook/claude-marketplace/plugins/yabook/skills/yabook/scripts'));
  assert.equal(yabook.findScripts('', [], home), claude);
  assert.equal(yabook.findScripts('', [{ scripts: old }], home), old);
  assert.equal(yabook.findScripts(recent, [{ scripts: old }], home), recent);
  assert.equal(yabook.findScripts('/nao/existe', [], home), claude);
});

test('sincronização usa apenas origem gerenciada ou configurada explicitamente', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'yabook-sync-home-'));
  const pool = path.join(home, '.local', 'share', 'yabook', 'plugins');
  const managed = scripts(path.join(pool, 'hash', 'skills', 'yabook', 'scripts'));
  const other = scripts(path.join(home, 'workspace', 'skills', 'yabook', 'scripts'));
  assert.equal(yabook.findSyncScripts('', home), null);
  const registry = path.join(home, '.agents', 'plugins', 'marketplace.json');
  fs.mkdirSync(path.dirname(registry), { recursive: true });
  fs.writeFileSync(registry, JSON.stringify({ plugins: [{ name: 'yabook', source: { source: 'local', path: './workspace' } }] }));
  assert.equal(yabook.findSyncScripts('', home), null);
  fs.writeFileSync(registry, JSON.stringify({ plugins: [{ name: 'yabook', source: { source: 'local', path: './.local/share/yabook/plugins/hash' } }] }));
  assert.equal(yabook.findSyncScripts('', home), managed);
  assert.equal(yabook.findSyncScripts(other, home), other);
});

test('parseHelp lê os grupos do índice geral', () => {
  const markdown = '# Help\n\n## Índice geral\n\n- contexto: `load`, `status`;\n- revisão: `diff`, `diff explain [arquivo]` (alterações);\n- sem comando\n\nPara tópico...\n\n- um comando: `nao`;\n\n## Outra\n- x: `nao`';
  assert.deepEqual(yabook.parseHelp(markdown), [
    { grupo: 'contexto', comandos: ['load', 'status'] },
    { grupo: 'revisão', comandos: ['diff', 'diff explain [arquivo]'] },
  ]);
  assert.deepEqual(yabook.parseHelp('sem índice'), []);
});

test('commandKey e commandPage apontam a página do comando', () => {
  assert.equal(yabook.commandKey('load'), 'load');
  assert.equal(yabook.commandKey('do sync'), 'sync');
  assert.equal(yabook.commandKey('do'), 'do');
  assert.equal(yabook.commandKey('diff explain [arquivo]'), 'diff');
  assert.equal(yabook.commandKey('memory index|context|retrieve'), 'memory');
  assert.equal(yabook.commandKey('do memory policy automatic|manual'), 'memory');
  assert.equal(yabook.commandPage('/p/skills/yabook/scripts', 'do sync'), path.join('/p/skills/yabook/references/help/comandos/sync.md'));
  assert.equal(yabook.commandPage(null, 'load'), null);
});

test('tasksPort usa tasks.port ou o padrão', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'yabook-cfg-'));
  const file = path.join(dir, 'config.json');
  assert.equal(yabook.tasksPort(file), 8765);
  assert.equal(yabook.memoryRoot(file), null);
  fs.writeFileSync(file, JSON.stringify({ tasks: { port: 9100 }, memory_root: '/m' }));
  assert.equal(yabook.tasksPort(file), 9100);
  assert.equal(yabook.memoryRoot(file), '/m');
});

test('serving detecta servidor ativo e porta livre', async () => {
  const server = http.createServer((req, res) => res.end('ok'));
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const { port } = server.address();
  assert.equal(await yabook.serving(port), true);
  await new Promise((done) => server.close(done));
  assert.equal(await yabook.serving(port), false);
});

test('temas declarados existem e estão em dia com o gerador', () => {
  const root = path.join(__dirname, '..');
  const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
  assert.deepEqual(manifest.contributes.themes.map((t) => t.label), ['YABook Escuro', 'YABook Claro']);
  // O VS Code grava a escolha pelo id; o rótulo antigo como id preserva o tema de quem já o usa.
  assert.deepEqual(manifest.contributes.themes.map((t) => t.id), ['YA LABS Escuro', 'YA LABS Claro']);
  for (const theme of manifest.contributes.themes) {
    const data = JSON.parse(fs.readFileSync(path.join(root, theme.path), 'utf8'));
    assert.equal(data.name, theme.label);
    assert.ok(data.colors['editor.background'] && data.tokenColors.length > 10);
  }
  const check = require('child_process').spawnSync('python3', [path.join(root, 'scripts', 'themes.py'), '--check'], { encoding: 'utf8' });
  assert.equal(check.status, 0, check.stdout);
});

test('terminal dos servidores roda fora da pasta do plugin, que o sync precisa trocar', async () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'yabook-home-'));
  const plugin = path.join(home, '.local/share/yabook/claude-marketplace/plugins/yabook');
  const dir = scripts(path.join(plugin, 'skills/yabook/scripts'));
  const args = [path.join(dir, 'yabook_tasks.py'), 'board', '--serve'];
  const options = yabook.serverTerminal('YABook Tasks', 'python', args, home);
  assert.deepEqual(options, { name: 'YABook Tasks', cwd: home, shellPath: 'python', shellArgs: args });
  assert.ok(path.relative(plugin, options.cwd).startsWith('..'));
  // Com um processo vivo nesse cwd, a pasta ainda pode ser trocada; no Windows, cwd dentro dela impediria.
  const child = require('child_process').spawn(process.execPath, ['-e', 'setTimeout(() => {}, 10000)'], { cwd: options.cwd });
  try {
    await new Promise((resolve, reject) => child.once('spawn', resolve).once('error', reject));
    fs.renameSync(plugin, `${plugin}-novo`);
  } finally {
    child.kill();
  }
});
