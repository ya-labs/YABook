'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const { acquire } = require('../lib/update-lock');
const { updateExtension, ADDRESSES } = require('../lib/extension-host-updater');

function release(version) {
  const bytes = Buffer.from(version);
  return { tag_name: `vscode-v${version}`, assets: [{ name: `yabook-${version}.vsix`, state: 'uploaded', size: bytes.length,
    digest: `sha256:${crypto.createHash('sha256').update(bytes).digest('hex')}` }] };
}

test('baixa releases verificadas, preserva backup e confirma versão instalada', async (t) => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'yabook-update-test-'));
  t.after(() => {
    const resolved = fs.realpathSync(home);
    assert.equal(path.dirname(resolved), fs.realpathSync(os.tmpdir()));
    fs.rmSync(resolved, { recursive: true });
  });
  let installed = '0.8.0';
  const calls = [];
  const run = async (exe, args, options) => {
    calls.push([exe, args, options]);
    if (exe === 'gh' && args[0] === 'api' && args[2].startsWith(`repos/${ADDRESSES[0]}/`)) throw Object.assign(new Error('falhou'), { stderr: 'HTTP 404' });
    if (exe === 'gh' && args[0] === 'api') return { stdout: JSON.stringify([release('0.8.0'), release('0.9.0')]) };
    if (exe === 'gh' && args[0] === 'release') {
      const name = args[args.indexOf('-p') + 1];
      const dir = args[args.indexOf('-D') + 1];
      fs.writeFileSync(path.join(dir, name), name.slice(7, -5));
      return { stdout: '' };
    }
    if (exe === 'python3') {
      if (args.includes('match')) return { stdout: JSON.stringify({ matches: true }) };
      const version = fs.readFileSync(args.at(-1), 'utf8');
      return { stdout: JSON.stringify({ publisher: 'yalabs', name: 'yabook', version, engines: { vscode: '^1.90.0' } }) };
    }
    if (args.includes('--list-extensions')) return { stdout: `yalabs.yabook@${installed}\n` };
    if (args.includes('--install-extension')) {
      installed = path.basename(args[args.indexOf('--install-extension') + 1]).slice(7, -5);
      return { stdout: '' };
    }
    throw new Error('Comando inesperado');
  };
  const result = await updateExtension({ python: 'python3', editorVersion: '1.95.0', codeExecutable: 'code', appRoot: '/app', installedPath: '/installed', profile: 'padrao', home, run });
  assert.equal(result.version, '0.9.0');
  assert.equal(installed, '0.9.0');
  assert.equal(fs.readFileSync(result.backup, 'utf8'), '0.8.0');
  assert.equal(calls.filter(([, args]) => args.includes('--install-extension')).length, 1);
  assert.equal(calls.find(([, args]) => args.includes('--install-extension'))[2].timeout, undefined);
  assert.equal(calls.find(([exe]) => exe === 'gh')[2].timeout, 120000);
  for (const [, args] of calls.filter(([, args]) => args[0] === 'release')) assert.equal(args[args.indexOf('-R') + 1], ADDRESSES[1]);
  assert.equal(fs.existsSync(path.join(home, '.local', 'share', 'yabook', 'locks', 'extension-update.lock')), true);
});

test('verifica versão no perfil atual sem autorizar instalação', async (t) => {
  const releases = [release('0.8.0'), release('0.9.0')];
  for (const [loadedVersion, status] of [['0.9.0', 'atualizada'], ['0.10.0', 'versao_local_mais_recente'], ['0.8.0', 'revisao']]) {
    await t.test(loadedVersion, async () => {
      const run = async (exe, args) => {
        assert.equal(exe, 'gh');
        assert.deepEqual(args, ['api', '--paginate', 'repos/ya-labs/YABook/releases?per_page=100']);
        return { stdout: JSON.stringify(releases) };
      };
      const result = await updateExtension({ loadedVersion, profile: '', run });
      assert.equal(result.status, status);
      if (status !== 'revisao') assert.equal(result.installedVersion, loadedVersion);
      else assert.match(result.reason, /Confirme o perfil padrão/);
    });
  }
});

test('usa o outro endereço só quando o primeiro não existe e recusa qualquer outro', async () => {
  const ask = async (existing, stderr = 'gh: Not Found (HTTP 404)') => {
    const seen = [];
    const run = async (exe, args) => {
      seen.push(args[2]);
      if (args[2] !== `repos/${existing}/releases?per_page=100`) throw Object.assign(new Error('falhou'), { stderr });
      return { stdout: JSON.stringify([release('0.9.0')]) };
    };
    const result = await updateExtension({ loadedVersion: '0.9.0', profile: '', run }).catch((error) => error);
    return { result, seen };
  };
  for (const [index, address] of ADDRESSES.entries()) {
    const { result, seen } = await ask(address);
    assert.equal(result.status, 'atualizada');
    assert.equal(seen.length, index + 1);
  }
  const other = await ask('outra/YABook');
  assert.ok(other.result instanceof Error);
  assert.deepEqual(other.seen, ADDRESSES.map((address) => `repos/${address}/releases?per_page=100`));
  assert.equal((await ask(ADDRESSES[1], 'gh: HTTP 503')).seen.length, 1);
});

test('pede confirmação do perfil quando a versão carregada é desconhecida', async () => {
  let calls = 0;
  const result = await updateExtension({ run: async () => { calls++; } });
  assert.equal(result.status, 'revisao');
  assert.equal(calls, 0);
});

test('trava abandonada permite nova atualização e exclui uma concorrente', async (t) => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'yabook-lock-test-'));
  t.after(() => fs.rmSync(home, { recursive: true }));
  const lock = path.join(home, 'extension-update.lock');
  fs.writeFileSync(lock, '');
  const release = await acquire('python3', lock);
  try {
    assert.equal(await acquire('python3', lock), null);
  } finally {
    await release();
  }
  const reacquired = await acquire('python3', lock);
  await reacquired();
});
