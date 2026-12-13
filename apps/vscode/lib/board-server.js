'use strict';

const { execFile } = require('child_process');
const http = require('http');
const net = require('net');
const { promisify } = require('util');
const run = promisify(execFile);

function boardServing(port) {
  return new Promise((resolve) => {
    const request = http.get({ host: '127.0.0.1', port, path: '/api/estado', agent: false }, (response) => {
      if (response.statusCode !== 200) {
        response.destroy();
        resolve(false);
        return;
      }
      let body = '';
      response.setEncoding('utf8');
      response.on('data', (chunk) => {
        body += chunk;
        if (body.length > 16 * 1024 * 1024) {
          response.destroy();
          resolve(false);
        }
      });
      response.on('aborted', () => resolve(false));
      response.on('error', () => resolve(false));
      response.on('end', () => {
        try {
          const state = JSON.parse(body);
          resolve(Array.isArray(state.tarefas) && Array.isArray(state.colunas) && typeof state.revisao === 'string');
        } catch {
          resolve(false);
        }
      });
    });
    const timeout = setTimeout(() => request.destroy(new Error('Tempo de resposta esgotado')), 3000);
    request.on('error', () => resolve(false));
    request.on('close', () => clearTimeout(timeout));
  });
}

// O PowerShell a frio somado à consulta CIM pode passar de 5 s no Windows.
const LISTENER_TIMEOUT_MS = 20000;

async function listener(port, exec = run) {
  const options = { windowsHide: true, timeout: LISTENER_TIMEOUT_MS, encoding: 'utf8' };
  const call = (file, args, opts) => exec(file, args, opts).catch((error) => {
    if (error.killed && error.signal) {
      throw new Error(`A identificação do processo na porta ${port} excedeu ${LISTENER_TIMEOUT_MS / 1000} s`);
    }
    throw error;
  });
  if (process.platform === 'win32') {
    const script = `
      $listeners = @(Get-NetTCPConnection -State Listen -ErrorAction Stop |
        Where-Object { $_.LocalPort -eq ${port} -and $_.LocalAddress -in '127.0.0.1','0.0.0.0','::' })
      if ($listeners.Count -eq 0) { return }
      if ($listeners.Count -ne 1) { throw 'Mais de um listener para a porta' }
      Get-CimInstance Win32_Process -Filter "ProcessId = $($listeners[0].OwningProcess)" -ErrorAction Stop |
        Select-Object ProcessId,CreationDate,CommandLine | ConvertTo-Json -Compress
    `;
    const { stdout } = await call('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], options);
    if (!stdout.trim()) return null;
    const { ProcessId, CreationDate, CommandLine } = JSON.parse(stdout);
    return { pid: ProcessId, started: CreationDate, command: CommandLine };
  }

  const { stdout } = await call('lsof', ['-nP', '-a', '-iTCP:' + port, '-sTCP:LISTEN', '-Fp'], options).catch((error) => {
    if (error.code === 1 && !error.stdout && !error.stderr) return { stdout: '' };
    throw error;
  });
  const pids = stdout.match(/^p\d+$/gm) || [];
  if (!pids.length) return null;
  if (pids.length !== 1) throw new Error('Mais de um processo escuta na porta');
  const pid = Number(pids[0].slice(1));
  const { stdout: details } = await call('ps', ['-p', String(pid), '-o', 'lstart=', '-o', 'args='], options);
  return { pid, started: details.trim().slice(0, 24), command: details.trim().slice(24).trim() };
}

function boardProcess(owner) {
  return owner?.pid > 0 && owner.started &&
    /^(?:"(?:[^"]*[\\/])?(?:python[\dw.]*|py)\.exe"|(?:\S*[\\/])?(?:python[\dw.]*|py)(?:\.exe)?)\s+(?:-[^\s]+\s+)*(?:"(?:[^"]*[\\/])?yabook_tasks\.py"|(?:[^\s"]*[\\/])?yabook_tasks\.py)\s+(?:--config\s+(?:"[^"]+"|\S+)\s+)?board\s+--serve(?:\s|$)/i.test(owner.command);
}

function portOccupied(port) {
  return new Promise((resolve, reject) => {
    const socket = net.connect({ host: '127.0.0.1', port });
    socket.setTimeout(1000, () => socket.destroy(new Error('Tempo esgotado ao verificar a porta')));
    socket.once('connect', () => {
      socket.destroy();
      resolve(true);
    });
    socket.once('error', (error) => error.code === 'ECONNREFUSED' ? resolve(false) : reject(error));
  });
}

async function stopBoard(port, { identify = listener, confirm = boardServing, terminate = process.kill, occupied = portOccupied } = {}) {
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Porta do quadro inválida');
  if (!(await occupied(port))) return;
  const owner = await identify(port);
  if (!boardProcess(owner) || !(await confirm(port))) throw new Error('A porta está ocupada por um processo que não foi identificado como o quadro');
  const current = await identify(port);
  if (!current) return;
  if (current.pid !== owner.pid || current.started !== owner.started || current.command !== owner.command) {
    throw new Error('O processo na porta mudou durante a verificação');
  }
  terminate(owner.pid, 'SIGTERM');
  for (let attempt = 0; attempt < 10; attempt += 1) {
    if (!(await occupied(port))) return;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error('A porta não foi liberada após encerrar o quadro');
}

module.exports = { boardServing, listener, stopBoard };
