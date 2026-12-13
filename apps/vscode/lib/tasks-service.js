'use strict';
const path = require('path');
const { promisify } = require('util');
const { execFile } = require('child_process');

const CREATE_TYPES = ['tarefa', 'issue', 'demanda', 'projeto', 'especificacao'];

function createTasksService({ python, scriptsDir, configFile, run = promisify(execFile) }) {
  async function cli(...args) {
    const dir = typeof scriptsDir === 'function' ? scriptsDir() : scriptsDir;  // resolvido a cada uso
    if (!dir) throw new Error('Scripts confiáveis não configurados');
    let stdout;
    try {
      ({ stdout } = await run(python, ['-X', 'utf8', path.join(dir, 'yabook_tasks.py'), '--config', configFile, ...args],
        { encoding: 'utf8', windowsHide: true, maxBuffer: 4 * 1024 * 1024 }));
    } catch (error) {
      // A CLI responde {"error": ...} com saída 1; mostra o motivo em vez da linha de comando.
      let reason;
      try { reason = JSON.parse(error.stdout || '').error; } catch { reason = null; }
      throw reason ? new Error(reason) : error;
    }
    return JSON.parse(stdout);
  }
  async function edit(id, field, value, revision) {
    if (!['coluna', 'proximo-passo'].includes(field)) throw new Error('Campo não permitido');
    if (!revision) throw new Error('Revisão da tarefa indisponível');
    return cli('edit', id, `--${field}`, value, '--revision', revision);
  }
  // Cria pela mesma CLI do agente; a validação do contrato da descrição continua no Python.
  async function create({ tipo, titulo, size, descricao, modelo }) {
    if (!CREATE_TYPES.includes(tipo)) throw new Error('Tipo não permitido');
    if (!titulo || !titulo.trim()) throw new Error('Informe o título');
    if (!Number.isInteger(size) || size < 1 || size > 5) throw new Error('Size deve ser de 1 a 5');
    if (!descricao || !descricao.trim()) throw new Error('Preencha a descrição');
    if (modelo && descricao.trim() === modelo.trim()) throw new Error('Substitua os exemplos do modelo pela descrição da tarefa');
    return cli('add', '--tipo', tipo, '--titulo', titulo.trim(), '--size', String(size), '--descricao', descricao);
  }
  return { cli, edit, create };
}

module.exports = { createTasksService, CREATE_TYPES };
