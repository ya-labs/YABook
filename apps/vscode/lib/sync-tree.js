'use strict';

const LABELS = { plugin: 'Plugin YABook', extensao: 'Extensão VS Code', memoria: 'Memória', tasks: 'Tasks' };
const STATUS = { pendente: 'Não verificado', sincronizando: 'Sincronizando', sincronizada: 'Atualizado', versao_local_mais_recente: 'Versão local mais recente', revisao: 'Revisão pendente', erro: 'Erro' };
const ICON = { pendente: 'circle-outline', sincronizando: 'sync~spin', sincronizada: 'pass', versao_local_mais_recente: 'pass', revisao: 'warning', erro: 'error' };
const KEY = 'yabook.syncHistory';

class SyncTree {
  constructor(vscode, state, storage) {
    this.vscode = vscode;
    this.state = state;
    this.storage = storage;
    this.history = storage.get(KEY, []);
    if (!Array.isArray(this.history)) this.history = [];
    this.seen = {};
    this.saving = Promise.resolve();
    this.changed = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.changed.event;
  }

  observe(state) {
    for (const [component, entry] of Object.entries(state)) {
      if (!LABELS[component] || !entry.checkedAt || this.seen[component] === entry.checkedAt) continue;
      this.seen[component] = entry.checkedAt;
      this.history.unshift({ component, status: entry.status, at: entry.checkedAt });
      this.history = this.history.slice(0, 50);
      const value = this.history.slice();
      this.saving = this.saving.then(() => this.storage.update(KEY, value)).catch(() => {
        this.historyError = true;
        this.changed.fire();
      });
    }
    this.changed.fire();
  }

  getTreeItem(item) { return item; }

  getChildren(item) {
    const v = this.vscode;
    if (item?.contextValue === 'sync-history') {
      if (this.historyError) return [new v.TreeItem('Não foi possível salvar o histórico')];
      if (!this.history.length) return [new v.TreeItem('Nenhuma sincronização registrada')];
      return this.history.map((entry) => {
        const child = new v.TreeItem(LABELS[entry.component] || entry.component);
        child.description = `${STATUS[entry.status] || entry.status} · ${new Date(entry.at).toLocaleString()}`;
        child.iconPath = new v.ThemeIcon(ICON[entry.status] || 'history');
        return child;
      });
    }
    if (item) return [];
    const state = this.state();
    const items = Object.entries(LABELS).map(([component, label]) => {
      const entry = state[component] || { status: 'pendente' };
      const node = new v.TreeItem(label, v.TreeItemCollapsibleState.None);
      const reload = entry.result?.restartRequired || entry.result?.detail?.reloadRequired;
      node.description = [STATUS[entry.status] || entry.status, entry.offline && 'offline', reload && 'recarregar'].filter(Boolean).join(' · ');
      const reason = entry.error || entry.result?.detail?.reason;
      node.tooltip = [node.description, entry.checkedAt && new Date(entry.checkedAt).toLocaleString(), reason].filter(Boolean).join('\n');
      node.iconPath = new v.ThemeIcon(ICON[entry.status] || 'question');
      node.contextValue = 'sync-component';
      node.component = component;
      node.command = { command: 'yabook.sync.componente', title: 'Sincronizar', arguments: [component] };
      return node;
    });
    const history = new v.TreeItem('Histórico', v.TreeItemCollapsibleState.Collapsed);
    history.contextValue = 'sync-history';
    history.iconPath = new v.ThemeIcon('history');
    items.push(history);
    return items;
  }
}

module.exports = { SyncTree, LABELS, STATUS };
