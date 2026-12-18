'use strict';

const LABELS = { plugin: 'Plugin YABook', extensao: 'Extensão VS Code', memoria: 'Memória', tasks: 'Tasks' };
const STATUS = { pendente: 'Não verificado', sincronizando: 'Sincronizando', sincronizada: 'Atualizado', versao_local_mais_recente: 'Versão local mais recente', revisao: 'Revisão pendente', erro: 'Não foi possível sincronizar' };
const ICON = { pendente: 'circle-outline', sincronizando: 'sync~spin', sincronizada: 'pass', versao_local_mais_recente: 'pass', revisao: 'warning', erro: 'error' };
const KEY = 'yabook.syncHistory';

function diagnostic(component, entry) {
  const detail = entry.result?.detail || {};
  const versions = [];
  for (const [caption, value] of [['instalada', detail.installedVersion], ['em uso', detail.loadedVersion],
    ['disponível', detail.version]]) {
    if (typeof value === 'string' && /^\d{1,8}\.\d{1,8}\.\d{1,8}$/.test(value)) versions.push(`${caption} ${value}`);
  }
  let code = 'indisponivel';
  let action = 'Confira a configuração e a conexão do componente e tente novamente.';
  if (entry.error === 'conflito' || detail.own?.status === 'conflict' || detail.status === 'conflict') {
    code = 'conflito';
    action = 'Há alterações concorrentes no mesmo registro. Revise antes de tentar novamente.';
  } else if (entry.error === 'validacao') {
    code = 'validacao';
    action = 'Confira a validação dos dados e o complemento confidencial local.';
  } else if (detail.reason === 'Atualização em andamento') {
    code = 'atualizacao_em_andamento';
    action = 'Aguarde a atualização na outra janela e tente novamente.';
  } else if (entry.status === 'revisao') {
    code = 'revisao';
    action = 'Há uma etapa pendente de revisão. Confira o estado do componente antes de tentar novamente.';
  }
  const stage = ['extensao', 'plugin'].includes(component) ? 'atualizar instalação' : 'integrar e publicar dados';
  const reason = typeof entry.reason === 'string' && entry.reason ? entry.reason : undefined;
  return { code, stage, action, versions, reason };
}

class SyncTree {
  constructor(vscode, state, storage) {
    this.vscode = vscode;
    this.state = state;
    this.storage = storage;
    this.history = storage.get(KEY, []);
    if (!Array.isArray(this.history)) this.history = [];
    this.success = storage.get(KEY + ".success", {});
    this.seen = {};
    this.saving = Promise.resolve();
    this.changed = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.changed.event;
  }

  observe(state) {
    for (const [component, entry] of Object.entries(state)) {
      if (!LABELS[component] || !entry.checkedAt || this.seen[component] === entry.checkedAt) continue;
      this.seen[component] = entry.checkedAt;
      if (['sincronizada', 'versao_local_mais_recente'].includes(entry.status)) this.success[component] = entry.checkedAt;
      this.history.unshift({ component, status: entry.status, at: entry.checkedAt });
      this.history = this.history.slice(0, 50);
      const value = this.history.slice();
      this.saving = this.saving.then(() => Promise.all([
        this.storage.update(KEY, value),
        this.storage.update(KEY + '.success', { ...this.success }),
      ])).catch(() => {
        this.historyError = true;
        this.changed.fire();
      });
    }
    this.changed.fire();
  }

  repairPrompt(component) {
    const entry = this.state()[component];
    if (!Object.hasOwn(LABELS, component) || !['erro', 'revisao'].includes(entry?.status)) return null;
    const { code, stage, action, versions, reason } = diagnostic(component, entry);
    return [`Investigue a falha de sincronização do YABook em ${LABELS[component]}.`,
      `Etapa: ${stage}. Código: ${code}.`, versions.length && `Versões: ${versions.join(', ')}.`,
      reason && `Motivo: ${reason}`, action, 'Preserve alterações locais e não exponha dados privados no diagnóstico.'].filter(Boolean).join(' ');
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
      const success = this.success[component] || this.history.find((record) => record.component === component
        && ['sincronizada', 'versao_local_mais_recente'].includes(record.status))?.at;
      if (success) node.description += ` · Último sucesso ${new Date(success).toLocaleString()}`;
      const problem = ['erro', 'revisao'].includes(entry.status);
      const { action, versions, reason } = diagnostic(component, entry);
      if (versions.length) node.description += ` · ${versions.join(' · ')}`;
      node.tooltip = [node.description, problem && reason, problem && action].filter(Boolean).join('\n');
      node.iconPath = new v.ThemeIcon(ICON[entry.status] || 'question');
      node.contextValue = ['erro', 'revisao'].includes(entry.status) ? 'sync-failed' : 'sync-component';
      node.component = component;
      node.command = { command: 'yabook.sync.componente', title: 'Tentar novamente', arguments: [component] };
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
