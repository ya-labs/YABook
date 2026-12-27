'use strict';

const { execFile } = require('child_process');
const path = require('path');
const { promisify } = require('util');
const runFile = promisify(execFile);

// Última linha do stderr, sem URLs, credenciais nem caminhos locais, para o diagnóstico do painel.
function failureReason(stderr) {
  const line = String(stderr || '').split(/\r?\n/).map((item) => item.trim()).filter(Boolean).pop();
  if (!line) return undefined;
  return line.replace(/https?:\/\/[^\s"'<>]+/g, '[URL]')
    .replace(/\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]+/g, '[credencial]')
    .replace(/(?:[A-Za-z]:)?(?:[\\/][^\s"'\\/:]+)+[\\/]([^\s"'\\/]+)/g, '<…>/$1')
    .slice(0, 300);
}

function isSynchronized(state) {
  const entries = Object.values(state);
  return entries.length > 0 && entries.every((entry) => ['sincronizada', 'versao_local_mais_recente'].includes(entry.status));
}

async function guardInitial({ initial, offline, decide, retry }) {
  if (!initial || offline) return { allowed: true, offline };
  let state = await initial;
  while (!isSynchronized(state)) {
    const choice = await decide(state);
    if (choice === 'offline') return { allowed: true, offline: true };
    if (choice !== 'retry' || !retry) return { allowed: false, offline: false };
    state = await retry();
  }
  return { allowed: true, offline: false };
}

function memoryStatus(result) {
  const failures = new Set(['conflict', 'refused', 'locked', 'pending_review', 'pending_push', 'pending_commit', 'offline', 'offline_or_invalid', 'local_only', 'error', 'failed']);
  if ([result.status, result.own?.status, result.publication?.status].some((status) => failures.has(status))) return 'revisao';
  if (result.own?.ahead > 0 && result.publication?.status !== 'published') return 'revisao';
  if ((result.curation?.candidates || []).length || (result.curation?.skipped_sources || []).length) return 'revisao';
  if ((result.sources || []).some((source) => failures.has(source.status))) return 'revisao';
  return 'sincronizada';
}

// `scriptsDir` pode ser uma função: o sync do plugin troca a pasta do pacote, então o caminho é resolvido a cada uso.
function createServices({ python, scriptsDir, memoryRoot, configFile, updatePlugin = false, updateExtension, execute = runFile }) {
  async function run(script, args) {
    const dir = typeof scriptsDir === 'function' ? scriptsDir() : scriptsDir;
    if (!dir) throw new Error('Scripts do YABook não encontrados');
    const { stdout } = await execute(python, ['-X', 'utf8', path.join(dir, script), ...args],
      { encoding: 'utf8', maxBuffer: 4 * 1024 * 1024, windowsHide: true });
    return JSON.parse(stdout);
  }
  const services = {
    memoria: async () => {
      if (!memoryRoot) throw new Error('Memória não configurada');
      const result = await run('yabook_memory.py', ['--root', memoryRoot, 'sync']);
      let status = memoryStatus(result);
      if (status === 'sincronizada') {
        const { stdout } = await execute('git', ['-C', memoryRoot, 'status', '--porcelain', '--untracked-files=normal'],
          { encoding: 'utf8', maxBuffer: 4 * 1024 * 1024, windowsHide: true });
        result.localChanges = stdout.split(/\r?\n/).filter(Boolean).length;
        if (result.localChanges) {
          status = 'revisao';
          result.reason = 'Há alterações locais da memória não publicadas';
        }
      }
      return { status, detail: result };
    },
    tasks: async () => {
      const result = await run('yabook_tasks.py', ['--config', configFile, 'sync']);
      return { status: 'sincronizada', detail: result };
    },
  };
  if (updatePlugin) services.plugin = async () => {
    const detail = await run('yabook_remote_update.py', ['--apply']);
    const reports = Object.values(detail.components || {});
    const valid = reports.length > 0 && reports.every((item) => ['updated', 'synchronized'].includes(item.status) &&
      !String(item.registration || '').startsWith('pending'));
    const reasons = reports.map((item) => item.reason).filter(Boolean);
    if (reasons.length) detail.reason = [...new Set(reasons)].join('\n');
    return { status: valid ? 'sincronizada' : 'revisao', detail,
      restartRequired: reports.some((item) => item.restart_required) };
  };
  if (updateExtension) services.extensao = async () => {
    const detail = await updateExtension();
    const status = { atualizada: 'sincronizada', versao_local_mais_recente: 'versao_local_mais_recente' };
    return { status: status[detail.status] || 'revisao', detail };
  };
  return services;
}

// O serviço de cada componente continua responsável por conflitos e publicação.
function createCoordinator(services, onChange = () => {}) {
  let running;
  let runningNames = new Set();
  let pending = {};
  const state = Object.fromEntries(Object.keys(services).map((name) => [name, { status: 'pendente' }]));

  function snapshot() {
    return Object.fromEntries(Object.entries(state).map(([name, value]) => [name, { ...value }]));
  }

  function update(name, value) {
    state[name] = value.status === 'sincronizando' ? value : { ...value, checkedAt: new Date().toISOString() };
    onChange(snapshot());
  }

  function sync(names = Object.keys(services)) {
    names = [...new Set(names)];
    for (const name of names) {
      if (!Object.hasOwn(services, name)) throw new Error(`Componente desconhecido: ${name}`);
    }
    if (running) {
      const missing = names.filter((name) => !runningNames.has(name));
      return missing.length ? running.then(() => sync(missing)) : running;
    }
    runningNames = new Set(names);
    pending = Object.fromEntries(names.map((name) => {
      update(name, { status: 'sincronizando' });
      const promise = Promise.resolve().then(() => services[name]()).then(
        (result) => update(name, { status: result.status, result }),
        (error) => {
          let output;
          try { output = JSON.parse(error.stdout); } catch { output = {}; }
          const code = ['conflito', 'validacao'].includes(output?.codigo) ? output.codigo : 'indisponivel';
          const files = Array.isArray(output?.arquivos) ? output.arquivos.filter((file) => typeof file === 'string') : [];
          const reason = files.length ? `Arquivos em conflito: ${files.join(', ')}`.slice(0, 300) : failureReason(error.stderr);
          update(name, { status: 'erro', error: code, ...(reason && { reason }) });
        },
      ).then(() => ({ ...state[name] }));
      return [name, promise];
    }));
    running = Promise.all(Object.values(pending)).then(snapshot).finally(() => { running = undefined; runningNames = new Set(); });
    return running;
  }

  function wait(name) {
    if (!Object.hasOwn(services, name)) throw new Error(`Componente desconhecido: ${name}`);
    return pending[name] || Promise.resolve({ ...state[name] });
  }

  return { sync, snapshot, wait };
}

module.exports = { failureReason, createCoordinator, createServices, memoryStatus, isSynchronized, guardInitial };
