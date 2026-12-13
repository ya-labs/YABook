'use strict';

const path = require('path');
const { execFile } = require('child_process');
const { promisify } = require('util');
const execute = promisify(execFile);

function createMemoryService({ python, scriptsDir, root, run = execute }) {
  async function cli(...args) {
    const dir = typeof scriptsDir === 'function' ? scriptsDir() : scriptsDir;  // resolvido a cada uso
    if (!root || !dir) throw new Error('Memória ou scripts confiáveis não configurados');
    const { stdout } = await run(python, ['-X', 'utf8', path.join(dir, 'yabook_memory.py'), '--root', root, ...args],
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

const KIND_LABELS = { profile: 'Perfil', preference: 'Preferências', knowledge: 'Conhecimento', procedure: 'Procedimentos',
  project: 'Projetos', topic: 'Assuntos', fonte: 'Fontes', experience: 'Experiências', evidence: 'Evidências' };

// Agrupa o índice por tipo, em ordem alfabética de título dentro de cada grupo.
function groupIndex(records) {
  const groups = new Map();
  for (const record of Array.isArray(records) ? records : []) {
    const kind = record.kind || 'outros';
    if (!groups.has(kind)) groups.set(kind, []);
    groups.get(kind).push(record);
  }
  return [...groups.entries()].map(([kind, items]) => ({
    kind, label: KIND_LABELS[kind] || kind,
    items: items.sort((a, b) => String(a.title || a.id).localeCompare(String(b.title || b.id), 'pt-BR')),
  })).sort((a, b) => a.label.localeCompare(b.label, 'pt-BR'));
}

class MemoryTree {
  constructor(vscode, service) {
    this.vscode = vscode;
    this.service = service;
    this.changed = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.changed.event;
  }
  refresh() { this.changed.fire(); }
  getTreeItem(node) { return node.item || node; }
  async getChildren(node) {
    const vscode = this.vscode;
    if (node && node.group) {
      return node.group.items.map((record) => {
        const item = new vscode.TreeItem(record.title || record.id);
        item.description = (record.scope || []).join(' · ');
        item.tooltip = record.id + (record.state ? ' (' + record.state + ')' : '');
        item.iconPath = new vscode.ThemeIcon('note');
        item.command = { command: 'yabook.memoria.abrir', title: 'Abrir memória', arguments: [record.id] };
        return { item };
      });
    }
    if (node && node.index) {
      try {
        return groupIndex(await this.service.cli('index')).map((group) => {
          const item = new vscode.TreeItem(group.label, vscode.TreeItemCollapsibleState.Collapsed);
          item.description = String(group.items.length);
          item.iconPath = new vscode.ThemeIcon('symbol-folder');
          return { item, group };
        });
      } catch (error) {
        const item = new vscode.TreeItem('Índice indisponível');
        item.description = error.message;
        item.iconPath = new vscode.ThemeIcon('warning');
        return [{ item }];
      }
    }
    if (node) return [];
    const actions = [
      ['Buscar memórias', 'search', 'yabook.memoria.buscar'],
      ['Propostas e novidades para revisão', 'comment-discussion', 'yabook.memoria.revisao'],
      ['Novidades externas', 'cloud-download', 'yabook.memoria.externas'],
      ['Histórico', 'history', 'yabook.memoria.historico'],
      ['Alterações locais e publicação', 'source-control', 'yabook.memoria.estado'],
    ].map(([label, icon, command]) => {
      const item = new vscode.TreeItem(label);
      item.iconPath = new vscode.ThemeIcon(icon);
      item.command = { command, title: label };
      return item;
    });
    if (!this.service) return actions;
    const index = new vscode.TreeItem('Navegar por tipo', vscode.TreeItemCollapsibleState.Collapsed);
    index.iconPath = new vscode.ThemeIcon('list-tree');
    return [...actions, { item: index, index: true }];
  }
}

module.exports = { createMemoryService, MemoryTree, groupIndex };
