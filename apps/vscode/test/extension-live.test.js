'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { updateExtension } = require('../lib/extension-host-updater');
const run = promisify(execFile);

test('atualiza releases reais em instalação isolada', { skip: !process.env.YABOOK_LIVE_VSCODE_TEST, timeout: 300000 }, async () => {
  const code = process.env.YABOOK_TEST_CODE;
  const appRoot = process.env.YABOOK_TEST_APP_ROOT;
  const python = process.env.YABOOK_TEST_PYTHON;
  assert.ok(code && appRoot && python);
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'yabook-vscode-live-'));
  const extensions = path.join(root, 'extensions');
  const profile = path.join(root, 'profile');
  const initial = path.join(root, 'yabook-0.6.0.vsix');
  await run('gh', ['release', 'download', 'vscode-v0.6.0', '-R', 'ya-labs/YABook', '-p', path.basename(initial), '-D', root], { windowsHide: true });
  const env = { ...process.env, ELECTRON_RUN_AS_NODE: '1', VSCODE_DEV: '' };
  const isolated = async (executable, args, options) => {
    if (executable !== code) return run(executable, args, options);
    return run(executable, [args[0], '--extensions-dir', extensions, '--user-data-dir', profile, ...args.slice(1)], options);
  };
  await isolated(code, [path.join(appRoot, 'out', 'cli.js'), '--install-extension', initial, '--force'], { env, windowsHide: true });
  const installedPath = path.join(extensions, 'yalabs.yabook-0.6.0');
  const result = await updateExtension({ python, editorVersion: '1.95.0', codeExecutable: code, appRoot,
    installedPath, loadedVersion: '0.6.0', profile: 'padrao', home: root, run: isolated });
  assert.equal(result.status, 'atualizada');
  assert.equal(result.version, '0.8.0');
  assert.equal(fs.existsSync(result.backup), true);
});
