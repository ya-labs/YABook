'use strict';
const path = require('path');
const { promisify } = require('util');
const { execFile } = require('child_process');

function createTasksService({ python, scriptsDir, configFile, run = promisify(execFile) }) {
  async function cli(...args) {
    if (!scriptsDir) throw new Error('Scripts confiáveis não configurados');
    const { stdout } = await run(python, ['-X', 'utf8', path.join(scriptsDir, 'yabook_tasks.py'), '--config', configFile, ...args],
      { encoding: 'utf8', windowsHide: true, maxBuffer: 4 * 1024 * 1024 });
    return JSON.parse(stdout);
  }
  async function edit(id, field, value, revision) {
    if (!['coluna', 'proximo-passo'].includes(field)) throw new Error('Campo não permitido');
    if (!revision) throw new Error('Revisão da tarefa indisponível');
    return cli('edit', id, `--${field}`, value, '--revision', revision);
  }
  return { cli, edit };
}

module.exports = { createTasksService };
