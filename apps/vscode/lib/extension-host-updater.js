'use strict';
const fs = require('fs/promises');
const path = require('path');
const os = require('os');
const { execFile } = require('child_process');
const { promisify } = require('util');
const release = require('./releases');
const updater = require('./extension-updater');
const { acquire } = require('./update-lock');

const execute = promisify(execFile);
const MAX_BYTES = 50 * 1024 * 1024;
// Endereços do repositório do YABook; a lista é a de repo_identity.py.
const ADDRESSES = ['ya-labs/YABook', 'nicolasmacardoso/YABook'];

async function updateExtension({ python, editorVersion, codeExecutable, appRoot, installedPath, loadedVersion, profile, home = os.homedir(), run = execute }) {
  const options = { encoding: 'utf8', timeout: 120000, maxBuffer: MAX_BYTES, windowsHide: true };
  let address;
  const listReleases = async () => {
    // Todas as páginas: as releases do plugin dividem a lista com as da extensão.
    for (const candidate of ADDRESSES) {
      try {
        const { stdout } = await run('gh', ['api', '--paginate', `repos/${candidate}/releases?per_page=100`], options);
        const available = JSON.parse(stdout);
        if (!Array.isArray(available)) throw new Error('Lista de releases inválida');
        address = candidate;
        return available;
      } catch (error) {
        // O outro endereço só entra quando este não existe.
        if (candidate === ADDRESSES.at(-1) || !String(error.stderr || '').includes('HTTP 404')) throw error;
      }
    }
  };

  if (profile !== 'padrao') {
    // A extensão carregada identifica a versão no perfil atual sem consultar o perfil padrão pela CLI.
    if (release.versionParts(loadedVersion)) {
      const plan = release.plan(loadedVersion, await listReleases());
      if (['atualizada', 'versao_local_mais_recente'].includes(plan.status)) return { ...plan, loadedVersion };
    }
    return { status: 'revisao', reason: 'Confirme o perfil padrão do VS Code antes de atualizar a extensão' };
  }
  const lockDir = path.join(home, '.local', 'share', 'yabook', 'locks');
  const backupDir = path.join(home, '.local', 'share', 'yabook', 'backups', 'vscode');
  await fs.mkdir(lockDir, { recursive: true });
  const lockPath = path.join(lockDir, 'extension-update.lock');
  const unlock = await acquire(python, lockPath);
  if (!unlock) return { status: 'revisao', reason: 'Atualização em andamento' };
  let temporary;
  const files = new Set();
  try {
    temporary = await fs.mkdtemp(path.join(os.tmpdir(), 'yabook-vsix-'));
    const codeArgs = [path.join(appRoot, 'out', 'cli.js')];
    const codeOptions = { ...options, env: { ...process.env, ELECTRON_RUN_AS_NODE: '1', VSCODE_DEV: '' } };
    const code = async (...args) => {
      const invocation = { ...codeOptions };
      if (args.includes('--install-extension')) delete invocation.timeout;
      return run(codeExecutable, [...codeArgs, ...args], invocation);
    };
    const installed = async () => {
      const { stdout } = await code('--list-extensions', '--show-versions');
      const matches = stdout.split(/\r?\n/).filter((line) => /^yalabs\.yabook@/i.test(line.trim()));
      if (matches.length !== 1) throw new Error('Versão instalada da extensão não identificada');
      return matches[0].trim().slice('yalabs.yabook@'.length);
    };
    const available = await listReleases();
    const paths = new Map();
    const installedVersion = await installed();
    const result = await updater.update({
      installedVersion, editorVersion, available, installed,
      download: async (asset) => {
        const file = path.join(temporary, asset.name);
        files.add(file);
        await run('gh', ['release', 'download', asset.tag, '-R', address, '-p', asset.name, '-D', temporary], options);
        const stat = await fs.lstat(file);
        if (!stat.isFile() || stat.size > MAX_BYTES) throw new Error('VSIX não é um arquivo regular ou excede o limite');
        paths.set(asset.version, file);
        return fs.readFile(file);
      },
      inspect: async (bytes) => {
        // A inspeção usa uma cópia própria para não depender da ordem dos downloads.
        const file = path.join(temporary, `manifest-${paths.size}.vsix`);
        await fs.writeFile(file, bytes, { flag: 'wx' });
        files.add(file);
        const { stdout: output } = await run(python, ['-X', 'utf8', path.join(__dirname, 'vsix_check.py'), 'inspect', file], options);
        return JSON.parse(output);
      },
      verifyInstalled: async (asset) => {
        if (!installedPath) return false;
        const { stdout: output } = await run(python, ['-X', 'utf8', path.join(__dirname, 'vsix_check.py'),
          'match', paths.get(asset.version), installedPath], options);
        return JSON.parse(output).matches === true;
      },
      saveBackup: async (asset, bytes) => {
        await fs.mkdir(backupDir, { recursive: true });
        const backup = path.join(backupDir, asset.name);
        try { await fs.writeFile(backup, bytes, { flag: 'wx' }); }
        catch (error) {
          if (error.code !== 'EEXIST' || !release.verify(await fs.readFile(backup), asset)) throw error;
        }
        if (!release.verify(await fs.readFile(backup), asset)) throw new Error('Backup não pôde ser validado');
        return backup;
      },
      install: async (asset) => code('--install-extension', paths.get(asset.version), '--force'),
    });
    if (result.status === 'atualizada' && loadedVersion && loadedVersion !== (result.version || installedVersion)) {
      result.version = result.version || installedVersion;
      result.reloadRequired = true;
    }
    return { ...result, loadedVersion, installedVersion: result.reloadRequired ? result.version : installedVersion };
  } finally {
    if (temporary) {
      for (const file of files) await fs.unlink(file).catch(() => {});
      await fs.rmdir(temporary).catch(() => {});
    }
    await unlock();
  }
}

module.exports = { updateExtension, ADDRESSES };
