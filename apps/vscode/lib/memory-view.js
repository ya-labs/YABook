'use strict';

const path = require('path');
const { execFile } = require('child_process');
const { promisify } = require('util');
const execute = promisify(execFile);

function createMemoryService({ python, scriptsDir, root, run = execute }) {
  async function cli(...args) {
    if (!root || !scriptsDir) throw new Error('Memória ou scripts confiáveis não configurados');
    const { stdout } = await run(python, ['-X', 'utf8', path.join(scriptsDir, 'yabook_memory.py'), '--root', root, ...args],
      { encoding: 'utf8', maxBuffer: 4 * 1024 * 1024, windowsHide: true });
    return JSON.parse(stdout);
  }
  async function localState() {
    if (!root) throw new Error('Memória não configurada');
    const options = { encoding: 'utf8', windowsHide: true };
    const status = await run('git', ['-C', root, 'status', '--porcelain'], options);
    let ahead;
    try {
      const result = await run('git', ['-C', root, 'rev-list', '--count', '@{upstream}..HEAD'], options);
      ahead = Number(result.stdout.trim());
      if (!Number.isSafeInteger(ahead)) ahead = null;
    } catch { ahead = null; }
    return { modificacoesLocais: status.stdout.split(/\r?\n/).filter(Boolean).length, commitsNaoPublicados: ahead };
  }
  return { cli, localState };
}

class MemoryTree {
  constructor(vscode) {
    this.vscode = vscode;
    this.changed = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.changed.event;
  }
  getTreeItem(item) { return item; }
  getChildren() {
    return [
      ['Buscar memórias', 'search', 'yabook.memoria.buscar'],
      ['Propostas e novidades para revisão', 'comment-discussion', 'yabook.memoria.revisao'],
      ['Novidades externas', 'cloud-download', 'yabook.memoria.externas'],
      ['Histórico', 'history', 'yabook.memoria.historico'],
      ['Alterações locais e publicação', 'source-control', 'yabook.memoria.estado'],
    ].map(([label, icon, command]) => {
      const item = new this.vscode.TreeItem(label);
      item.iconPath = new this.vscode.ThemeIcon(icon);
      item.command = { command, title: label };
      return item;
    });
  }
}

module.exports = { createMemoryService, MemoryTree };
