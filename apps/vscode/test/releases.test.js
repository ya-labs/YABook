'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const releases = require('../lib/releases');
const updater = require('../lib/extension-updater');

function release(version, bytes = Buffer.from(version)) {
  return { tag_name: `vscode-v${version}`, draft: false, prerelease: false,
    assets: [{ name: `yabook-${version}.vsix`, state: 'uploaded', size: bytes.length, digest: `sha256:${crypto.createHash('sha256').update(bytes).digest('hex')}` }] };
}

test('compara versões numericamente e ignora prévias e assets sem hash', () => {
  const list = [release('0.8.0'), release('0.10.0'), { ...release('0.11.0'), prerelease: true },
    { ...release('0.12.0'), assets: [{ name: 'yabook-0.12.0.vsix', state: 'uploaded' }] }];
  const result = releases.plan('0.8.0', list);
  assert.equal(result.latest.version, '0.10.0');
  assert.equal(result.previous.version, '0.8.0');
  assert.equal(releases.plan('0.10.0', list).status, 'atualizada');
  assert.equal(releases.plan('0.9.0', list).status, 'revisao');
});

test('confere conteúdo antes de instalar e rejeita versões inválidas', () => {
  const asset = releases.releaseAsset(release('0.8.0'));
  assert.equal(releases.verify(Buffer.from('0.8.0'), asset), true);
  assert.equal(releases.verify(Buffer.from('alterado'), asset), false);
  assert.throws(() => releases.plan('dev', [release('1.0.0')]), /não identificada/);
});

test('atualização verifica VSIX e recupera a versão anterior em falha', async () => {
  const calls = [];
  let version = '0.8.0';
  const params = {
    installedVersion: version, editorVersion: '1.95.0', available: [release('0.8.0'), release('0.9.0')],
    download: async (asset) => Buffer.from(asset.version),
    inspect: async (bytes) => ({ publisher: 'yalabs', name: 'yabook', version: bytes.toString(), engines: { vscode: '^1.90.0' } }),
    verifyInstalled: async () => true, saveBackup: async () => 'backup',
    install: async (asset) => { calls.push(asset.version); version = asset.version; if (asset.version === '0.9.0') throw new Error('falhou'); },
    installed: async () => version,
  };
  await assert.rejects(() => updater.update(params), /versão anterior recuperada/);
  assert.deepEqual(calls, ['0.9.0', '0.8.0']);
});

test('VSIX incompatível é recusado antes de instalar', async () => {
  let installs = 0;
  const params = {
    installedVersion: '0.8.0', editorVersion: '1.89.0', available: [release('0.8.0'), release('0.9.0')],
    download: async (asset) => Buffer.from(asset.version),
    inspect: async (bytes) => ({ publisher: 'yalabs', name: 'yabook', version: bytes.toString(), engines: { vscode: '^1.90.0' } }),
    verifyInstalled: async () => true, saveBackup: async () => 'backup', install: async () => { installs++; }, installed: async () => '0.8.0',
  };
  await assert.rejects(() => updater.update(params), /Compatibilidade/);
  assert.equal(installs, 0);
});

test('não sobrescreve instalação local que difere da release anterior', async () => {
  let installs = 0;
  const params = {
    installedVersion: '0.8.0', editorVersion: '1.95.0', available: [release('0.8.0'), release('0.9.0')],
    download: async (asset) => Buffer.from(asset.version),
    inspect: async (bytes) => ({ publisher: 'yalabs', name: 'yabook', version: bytes.toString(), engines: { vscode: '^1.90.0' } }),
    verifyInstalled: async () => false, saveBackup: async () => 'backup',
    install: async () => { installs++; }, installed: async () => '0.8.0',
  };
  assert.equal((await updater.update(params)).status, 'revisao');
  assert.equal(installs, 0);
});
