'use strict';
// Extensão YABook: camada de visualização sobre os arquivos que os scripts Python do YABook geram.
const path = require('path');
const vscode = require('vscode');
const sessions = require('./lib/sessions');
const explain = require('./lib/explain');
const yabook = require('./lib/yabook');
const boardServer = require('./lib/board-server');
const tasksLib = require('./lib/tasks');
const agoraLib = require('./lib/agora');
const agoraViewLib = require('./lib/agora-view');
const agoraHours = require('./lib/agora-hours');
const reviewLib = require('./lib/review');
const syncLib = require('./lib/sync');
const { SyncTree, LABELS: syncLabels, STATUS: syncStatuses } = require('./lib/sync-tree');
const { createTasksPanel } = require('./lib/tasks-panel');
const { createMemoryPanel } = require('./lib/memory-panel');
const { createMemoryService, MemoryTree } = require('./lib/memory-view');
const { createTasksService, CREATE_TYPES } = require('./lib/tasks-service');
const extensionUpdater = require('./lib/extension-host-updater');
const childProcess = require('child_process');
const fs = require('fs');
const os = require('os');
let syncController;
let refreshStatus;
let reviewStore = { get: () => ({}), save: () => {} };
let onReviewChange = () => {};
let syncInitial;
const syncOffline = {};
let refreshSyncPanel = () => {};

async function ensureInitialSync(component) {
  const result = await syncLib.guardInitial({
    initial: syncInitial && (syncController ? syncController.wait(component).then((entry) => ({ [component]: entry })) :
      syncInitial.then((state) => ({ [component]: state[component] || { status: 'erro' } }))),
    offline: syncOffline[component],
    decide: async () => {
      const choice = await vscode.window.showWarningMessage(
        'YABook: a sincronização inicial não foi concluída. Continuar offline pode usar dados desatualizados.',
        { modal: true }, 'Continuar offline', 'Tentar novamente');
      return choice === 'Continuar offline' ? 'offline' : choice === 'Tentar novamente' ? 'retry' : 'cancel';
    },
    retry: syncController ? async () => {
      await syncInitial;
      syncInitial = syncController.sync([component]);
      const entry = await syncController.wait(component);
      return { [component]: entry };
    } : null,
  });
  if (syncOffline[component] !== result.offline) {
    syncOffline[component] = result.offline;
    refreshSyncPanel();
  }
  return result.allowed;
}

function settings() {
  return vscode.workspace.getConfiguration('yabook');
}

function scriptsDir() {
  const found = yabook.findScripts(settings().get('scriptsDir'), sessions.listSessions(base()));
  if (!found) {
    vscode.window.showErrorMessage('YABook: scripts do plugin não encontrados. Defina yabook.scriptsDir.');
  }
  return found;
}

function configFile() {
  return process.env.YABOOK_CONFIG || path.join(os.homedir(), '.config', 'yabook', 'config.json');
}

// Servidor local em terminal próprio: fica visível e fecha com o terminal. Reaproveita o que já responde.
async function startServer(name, port, args, restartScripts = null) {
  let started = false;
  if (restartScripts || !(await yabook.serving(port))) {
    const scripts = restartScripts || scriptsDir();
    if (!scripts) return;
    let terminal = vscode.window.terminals.find((t) => t.name === name);
    if (terminal) terminal.dispose();
    started = true;
    terminal = vscode.window.createTerminal(yabook.serverTerminal(name, settings().get('python') || 'python3', args(scripts)));
    const ready = await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: `YABook: iniciando ${name}…` },
      () => yabook.waitServing(port, 20, 300, restartScripts ? boardServer.boardServing : yabook.serving)
    );
    if (!ready) {
      terminal.show();
      vscode.window.showErrorMessage(`YABook: ${name} não respondeu na porta ${port}; veja o terminal.`);
      return;
    }
  }
  return { port, started };
}

async function openServer(name, port, args, suffix = '') {
  if (await startServer(name, port, args)) await vscode.env.openExternal(vscode.Uri.parse(`http://127.0.0.1:${port}/${suffix}`));
}

async function openMemoryMap() {
  if (!(await ensureInitialSync('memoria'))) return;
  const port = settings().get('memoryMapPort') || 8766;
  const root = yabook.memoryRoot(configFile());
  if (!root) {
    vscode.window.showErrorMessage('YABook: memory_root ausente na configuração do YABook; rode a configuração da memória.');
    return undefined;
  }
  return openServer('YABook: mapa de memória', port,
    (scripts) => [path.join(scripts, 'yabook_memory.py'), '--root', root, 'map', '--serve', '--port', String(port)]);
}

function tasksPort() {
  return settings().get('tasksPort') || yabook.tasksPort(configFile());
}

function boardArgs(port) {
  return (scripts) => [path.join(scripts, 'yabook_tasks.py'), 'board', '--serve', '--port', String(port)];
}

let restartingBoard;
let tasksPanel;

async function startTasks() {
  if (!(await ensureInitialSync('tasks'))) return undefined;
  await restartingBoard;
  const port = tasksPort();
  return startServer('YABook Tasks', port, boardArgs(port));
}

async function openTasksInBrowser(suffix = '') {
  const board = await startTasks();
  if (board) await vscode.env.openExternal(vscode.Uri.parse(`http://127.0.0.1:${board.port}/${typeof suffix === 'string' ? suffix : ''}`));
}

// Com a aba do Tasks aberta, os atalhos de card vão para ela; sem ela, para o navegador.
function openTasks(suffix = '') {
  return tasksPanel?.isOpen() ? tasksPanel.open(typeof suffix === 'string' ? suffix : '') : openTasksInBrowser(suffix);
}

function restartTasks() {
  if (restartingBoard) return restartingBoard;
  restartingBoard = (async () => {
    if (!(await ensureInitialSync('tasks'))) return;
    const port = tasksPort();
    const configured = settings().get('scriptsDir');
    const scripts = configured ? scriptsDir() : yabook.findSyncScripts() || scriptsDir();
    if (!scripts) return;
    if (tasksPanel && !(await tasksPanel.mayReplace())) return;  // antes de parar: a página perde a permissão de salvar
    await boardServer.stopBoard(port);
    if (!(await startServer('YABook Tasks', port, boardArgs(port), scripts))) return;
    if (tasksPanel?.isOpen()) setImmediate(() => tasksPanel.load());  // depois de liberar `restartingBoard`, que ela espera
    else await vscode.env.openExternal(vscode.Uri.parse(`http://127.0.0.1:${port}/`));
  })().catch((error) => {
    vscode.window.showErrorMessage(`YABook: não foi possível reiniciar o quadro. ${error.message}`);
  }).finally(() => { restartingBoard = undefined; });
  return restartingBoard;
}

async function offerBoardRestart() {
  if (!(await boardServer.boardServing(tasksPort()))) return;
  const action = 'Reiniciar o quadro';
  const choice = await vscode.window.showInformationMessage('YABook: o quadro aberto pode estar usando o plugin anterior.', action);
  if (choice === action) await restartTasks();
}

// Detalhes da tarefa pela CLI do YABook (`show`), sem reimplementar o formato do quadro.
function showTask(id) {
  const scripts = yabook.findScripts(settings().get('scriptsDir'), sessions.listSessions(base()));
  if (!scripts || !id) return null;
  try {
    const output = childProcess.execFileSync(settings().get('python') || 'python3', [path.join(scripts, 'yabook_tasks.py'), 'show', id],
      { encoding: 'utf8', timeout: 8000 });
    return JSON.parse(output);
  } catch (error) {
    return null;
  }
}

async function openTaskDetails() {
  const id = tasksLib.activeId(tasksLib.tasksRoot(configFile()));
  const task = showTask(id);
  if (!task) {
    vscode.window.showInformationMessage(id ? `YABook: não foi possível ler a tarefa ${id}.` : 'YABook: nenhuma tarefa ativa.');
    return;
  }
  const folder = path.join(os.tmpdir(), 'yabook-tarefas');
  fs.mkdirSync(folder, { recursive: true });
  const file = path.join(folder, `${id}.md`);
  fs.writeFileSync(file, tasksLib.markdown(task), 'utf8');
  await vscode.commands.executeCommand('markdown.showPreview', vscode.Uri.file(file));
}

// Branch do primeiro workspace, só para exibição.
function workspaceBranch() {
  const [folder] = (vscode.workspace.workspaceFolders || []).map((f) => f.uri.fsPath);
  if (!folder) return null;
  try {
    return childProcess.execFileSync('git', ['-C', folder, 'rev-parse', '--abbrev-ref', 'HEAD'],
      { encoding: 'utf8', timeout: 3000, windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] }).trim() || null;
  } catch (error) {
    return null;
  }
}

// Conversas de Claude e Codex em andamento ou recentes, com tarefa e estado (CLI `conversas`).
class AgoraView {
  constructor(service, completions, hideDemands, removals, retro) {
    this.retro = retro;
    this.service = service;
    this.completions = completions;
    this.hideDemands = hideDemands;
    this.removals = removals;
    this.loaded = { chats: [], hasCentral: false };
    this.chats = new Map();
    this.request = 0;
  }

  resolveWebviewView(view) {
    this.view = view;
    view.webview.options = { enableScripts: true, localResourceRoots: [] };
    view.webview.onDidReceiveMessage((message) => this.handle(message));
    view.onDidChangeVisibility(() => this.refresh());
    view.onDidDispose(() => {
      if (this.view === view) this.view = undefined;
    });
    view.webview.html = agoraViewLib.page();
  }

  async handle(message) {
    if (message?.action === 'ready') return this.refresh();
    if (message?.action === 'restore') return this.restore();
    if (message?.action === 'retro-copy') {
      await vscode.env.clipboard.writeText(agoraHours.RETRO_COMMAND);
      return vscode.window.showInformationMessage(`Comando copiado. Cole ${agoraHours.RETRO_COMMAND} num chat.`);
    }
    if (message?.action === 'retro-later') {
      await this.retro.postpone(agoraHours.localDay());
      return this.render();
    }
    const chat = this.chats.get(message?.key);
    if (!chat) return;
    if (message.action === 'remove') {
      await this.removals.set(agoraLib.withRemoval(this.removals.get(), this.loaded.chats, message.key));
      return this.render();
    }
    if (message.action === 'hours' && chat.soltas) {
      await agoraHours.resolveHours({ vscode, service: this.service(), chat, ready: () => ensureInitialSync('tasks') });
      return this.refresh();
    }
    if (message.action === 'open') {
      if (agoraLib.conversationUri(chat, vscode.env.uriScheme)) {
        return vscode.commands.executeCommand('yabook.agora.conversa', chat);
      }
      if (chat.tarefa) return vscode.commands.executeCommand('yabook.agora.abrir', { task: chat.tarefa });
    }
    if (message.action !== 'actions') return;
    const choices = [];
    if (chat.tarefa) choices.push({ label: 'Abrir tarefa no YABook Tasks', command: 'yabook.agora.abrir',
      item: { task: chat.tarefa } });
    const number = agoraLib.demandNumber(chat);
    if (number && (await vscode.commands.getCommands(true)).includes(agoraLib.CENTRAL_COMMAND)) {
      choices.push({ label: 'Abrir na Central de chamados', command: 'yabook.agora.abrirNaCentral',
        item: { demandNumber: number } });
    }
    if (!choices.length) return;
    const choice = await vscode.window.showQuickPick(choices);
    if (choice) await vscode.commands.executeCommand(choice.command, choice.item);
  }

  async restore() {
    const removed = this.removals.get();
    const choices = this.loaded.chats.filter((chat) => agoraLib.isRemoved(chat, removed)).map((chat) => {
      const { title, detail } = agoraViewLib.conversationLabel(chat);
      return { label: title, description: [detail, agoraLib.ago(chat.ts)].filter(Boolean).join(' · '), key: agoraLib.chatKey(chat) };
    });
    if (!choices.length) return;
    const picked = await vscode.window.showQuickPick(choices, { canPickMany: true, matchOnDescription: true,
      placeHolder: 'Escolha as conversas que voltam ao painel Agora' });
    if (!picked?.length) return;
    await this.removals.set(agoraLib.withoutRemovals(this.removals.get(), picked.map((item) => item.key)));
    return this.render();
  }

  async refresh() {
    const view = this.view;
    if (!view?.visible) return;
    const request = ++this.request;
    let chats, hasCentral, retro;
    try {
      const data = await this.service().cli('conversas', '--horas', '0', '--desta-maquina');
      chats = agoraHours.withLooseHours(data.conversas || [], data.horas_sem_tarefa);
      retro = data.retro;
      hasCentral = chats.some(agoraLib.demandNumber)
        && (await vscode.commands.getCommands(true)).includes(agoraLib.CENTRAL_COMMAND);
    } catch {
      if (request === this.request && view === this.view) {
        this.chats.clear();
        this.loaded = { chats: [], hasCentral: false };
        await view.webview.postMessage({ recent: '<p class="notice">Conversas indisponíveis</p>', archived: '', hidden: 0 });
      }
      return;
    }
    if (request !== this.request || view !== this.view) return;
    this.loaded = { chats, hasCentral, retro };
    await this.render();
  }

  async render() {
    const { chats, hasCentral, retro } = this.loaded;
    const removals = this.removals.get();
    const kept = chats.filter((chat) => !agoraLib.isRemoved(chat, removals));
    const { visible, hidden } = agoraLib.filterChats(kept, hasCentral && this.hideDemands());
    const recent = [], archived = [], older = [];
    let olderMinutes = 0;
    const now = Date.now();
    const options = { now, seen: this.completions.get(), scheme: vscode.env.uriScheme, hasCentral };
    this.chats = new Map();
    for (const chat of agoraLib.order(visible)) {
      const key = agoraLib.chatKey(chat);
      this.chats.set(key, chat);
      const expired = chat.estado !== 'trabalhando' && now - Date.parse(chat.ts) > 7 * 86400000;
      const past = agoraHours.isOlder(chat, now);
      if (past) olderMinutes += chat.soltas.minutos;
      (past ? older : expired ? archived : recent).push(agoraViewLib.chatRow(chat, key, options));
    }
    await this.view?.webview.postMessage({ recent: recent.join('') || '<p class="notice">Nenhuma conversa recente</p>',
      archived: archived.join(''), archivedCount: archived.length, hidden, removed: chats.length - kept.length,
      older: older.join(''), olderLabel: `Dias anteriores · ${agoraHours.duration(olderMinutes)} sem tarefa (${older.length})`,
      notices: agoraHours.retroVisible(retro, this.retro.postponed(), now) ? agoraViewLib.retroNotice(retro) : '' });
  }
}

class TaskTree {
  constructor(memory) {
    this.memory = memory;
    this.changed = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.changed.event;
  }

  refresh() {
    this.changed.fire();
  }

  getTreeItem(node) {
    return node;
  }

  async getChildren(node) {
    if (node) return [];
    const id = tasksLib.activeId(tasksLib.tasksRoot(configFile()));
    if (!id) {
      const empty = new vscode.TreeItem('Sem tarefa ativa', vscode.TreeItemCollapsibleState.None);
      empty.description = 'rode task start no agente';
      empty.iconPath = new vscode.ThemeIcon('circle-slash');
      return [empty];
    }
    const data = (showTask(id) || { data: { id } }).data;
    const title = new vscode.TreeItem(data.titulo || id, vscode.TreeItemCollapsibleState.None);
    title.description = [data.numero && `#${data.numero}`, data.coluna].filter(Boolean).join(' · ');
    title.tooltip = 'Abrir os detalhes da tarefa';
    title.iconPath = new vscode.ThemeIcon('tasklist');
    title.command = { command: 'yabook.tarefa.detalhes', title: 'Detalhes' };
    const items = [title];
    const links = data.memorias || [];
    const records = links.length ? await this.memory.cli('index').catch(() => []) : [];
    const titles = new Map(records.map((record) => [record.id, record.title]));
    for (const memory of links) {
      const item = new vscode.TreeItem(titles.get(memory) || memory);
      item.iconPath = new vscode.ThemeIcon('note');
      item.tooltip = 'Memória relacionada';
      item.command = { command: 'yabook.memoria.abrir', title: 'Abrir memória relacionada', arguments: [memory] };
      items.push(item);
    }
    for (const ref of [].concat(data.issue || [])) {
      const issue = new vscode.TreeItem(ref, vscode.TreeItemCollapsibleState.None);
      issue.iconPath = new vscode.ThemeIcon('issues');
      const url = tasksLib.issueUrl(ref);
      if (url) issue.command = { command: 'vscode.open', title: 'Abrir issue', arguments: [vscode.Uri.parse(url)] };
      items.push(issue);
    }
    for (const repo of [...new Set([].concat(data.issue || []).map(tasksLib.repoUrl).filter(Boolean))]) {
      const item = new vscode.TreeItem(`Repositório ${repo.replace('https://github.com/', '')}`, vscode.TreeItemCollapsibleState.None);
      item.iconPath = new vscode.ThemeIcon('repo');
      item.command = { command: 'vscode.open', title: 'Abrir repositório', arguments: [vscode.Uri.parse(repo)] };
      items.push(item);
    }
    const branch = workspaceBranch();
    if (branch) {
      const item = new vscode.TreeItem(`Branch atual: ${branch}`, vscode.TreeItemCollapsibleState.None);
      item.iconPath = new vscode.ThemeIcon('git-branch');
      item.tooltip = 'Somente leitura: a extensão nunca troca de branch automaticamente.';
      items.push(item);
    }
    const hours = tasksLib.loggedHours(tasksLib.tasksRoot(configFile()), id);
    if (hours) {
      const item = new vscode.TreeItem(`Horas lançadas: ${hours.toLocaleString('pt-BR')} h`, vscode.TreeItemCollapsibleState.None);
      item.iconPath = new vscode.ThemeIcon('watch');
      item.tooltip = 'Somente leitura: horas não são lançadas automaticamente.';
      items.push(item);
    }
    if (data.proximo_passo) {
      const next = new vscode.TreeItem(data.proximo_passo, vscode.TreeItemCollapsibleState.None);
      next.iconPath = new vscode.ThemeIcon('arrow-right');
      next.tooltip = 'Próximo passo';
      items.push(next);
    }
    const site = new vscode.TreeItem('Abrir no site do YABook Tasks', vscode.TreeItemCollapsibleState.None);
    site.iconPath = new vscode.ThemeIcon('link-external');
    site.command = { command: 'yabook.tarefa.site', title: 'Abrir no site' };
    items.push(site);
    return items;
  }
}

async function openHelp() {
  const scripts = scriptsDir();
  const file = yabook.helpFile(scripts);
  if (file && fs.existsSync(file)) await vscode.commands.executeCommand('markdown.showPreview', vscode.Uri.file(file));
}

async function copyCommand(token) {
  const command = typeof token === 'string' ? token : token && token.command;
  if (!command) return;
  await vscode.env.clipboard.writeText(`$yabook ${command}`);
  vscode.window.setStatusBarMessage(`YABook: "$yabook ${command}" copiado`, 2500);
}

class HelpTree {
  constructor() {
    this.changed = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.changed.event;
  }

  refresh() {
    this.changed.fire();
  }

  getTreeItem(node) {
    return node.item;
  }

  action(label, icon, command, tooltip) {
    const item = new vscode.TreeItem(label, vscode.TreeItemCollapsibleState.None);
    item.iconPath = new vscode.ThemeIcon(icon);
    item.command = { command, title: label };
    item.tooltip = tooltip;
    return { item };
  }

  getChildren(node) {
    if (node) return [];
    return [
      this.action('Ver alterações da última rodada', 'debug-step-over', 'yabook.diff.abrirRodada', 'O que o agente mudou desde a sua última mensagem'),
      this.action('Ver alterações da última sessão', 'diff-multiple', 'yabook.diff.abrir', 'Tudo o que o agente mudou na sessão'),
      this.action('Abrir o Tasks', 'checklist', 'yabook.tasks.aba', 'Abre o Tasks numa aba do VS Code'),
      this.action('Abrir YABook Tasks no navegador', 'globe', 'yabook.tasks.site', 'Inicia o site do Tasks, se preciso'),
      this.action('Reiniciar o quadro do Tasks', 'refresh', 'yabook.tasks.reiniciar', 'Reinicia o servidor do quadro com o plugin instalado'),
      this.action('Abrir mapa de memória no navegador', 'type-hierarchy', 'yabook.memoria.mapa', 'Inicia o mapa de memória, se preciso'),
      this.action('Abrir ajuda completa', 'book', 'yabook.ajuda.abrir', 'help.md da versão instalada'),
    ];
  }
}

function helpGroups() {
  const file = yabook.helpFile(yabook.findScripts(settings().get('scriptsDir'), sessions.listSessions(base())));
  return file && fs.existsSync(file) ? yabook.parseHelp(fs.readFileSync(file, 'utf8')) : [];
}

// Abre a página do comando em pré-visualização; sem página, a ajuda geral.
async function openCommand(token) {
  const command = typeof token === 'string' ? token : token && token.command;
  if (!command) return;
  const page = yabook.commandPage(scriptsDir(), command);
  if (page && fs.existsSync(page)) {
    await vscode.commands.executeCommand('markdown.showPreview', vscode.Uri.file(page));
    return;
  }
  vscode.window.showWarningMessage(`YABook: sem página para "${command}" nesta versão; abrindo a ajuda geral.`);
  await openHelp();
}

async function pickCommand() {
  const choices = helpGroups().flatMap((group) => group.comandos.map((command) => ({ label: `$yabook ${command}`, description: group.grupo, command })));
  const choice = await vscode.window.showQuickPick(choices, { placeHolder: 'Comando do YABook', matchOnDescription: true });
  if (choice) await openCommand(choice.command);
}

class CommandsTree {
  constructor() {
    this.changed = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.changed.event;
  }

  refresh() {
    this.changed.fire();
  }

  getTreeItem(node) {
    return node.item;
  }

  getChildren(node) {
    if (node && node.group) {
      return node.group.comandos.map((command) => {
        const item = new vscode.TreeItem(`$yabook ${command}`, vscode.TreeItemCollapsibleState.None);
        item.iconPath = new vscode.ThemeIcon('terminal');
        item.tooltip = 'Abrir a explicação do comando';
        item.contextValue = 'comando';
        item.command = { command: 'yabook.comandos.abrir', title: 'Abrir explicação', arguments: [command] };
        return { item, command };
      });
    }
    if (node) return [];
    return helpGroups().map((group) => {
      const item = new vscode.TreeItem(group.grupo, vscode.TreeItemCollapsibleState.Collapsed);
      item.iconPath = new vscode.ThemeIcon('symbol-namespace');
      item.description = `${group.comandos.length}`;
      return { item, group };
    });
  }
}

const EMPTY = 'yabook-vazio';
let comments;
let threads = [];

function clearExplanations() {
  threads.forEach((thread) => thread.dispose());
  threads = [];
}

// Explicações como comentários somente leitura ancorados em cada bloco; valem no diff e no editor comum.
function showExplanations(session, viewKey) {
  clearExplanations();
  for (const row of explain.anchors(session, viewKey)) {
    const markdown = new vscode.MarkdownString(row.markdown);
    const comment = { body: markdown, mode: vscode.CommentMode.Preview, author: { name: 'YABook' } };
    const range = new vscode.Range(row.start, 0, row.end, 0);
    const thread = comments.createCommentThread(vscode.Uri.file(row.file), range, [comment]);
    thread.canReply = false;
    thread.label = `Explicação ${row.id}`;
    thread.collapsibleState = vscode.CommentThreadCollapsibleState.Expanded;
    threads.push(thread);
  }
  return threads.length;
}

async function browseExplanations() {
  const [session] = workspaceSessions();
  const rows = session ? explain.anchors(session) : [];
  if (!rows.length) {
    vscode.window.showInformationMessage('YABook: a sessão mais recente não tem explicações. Peça `$yabook diff explain` ao agente.');
    return;
  }
  const key = explain.load(session).visao || 'sessao';
  showExplanations(session, key);
  const choice = await vscode.window.showQuickPick(
    rows.map((row) => ({ label: `${row.id} · ${row.arquivo}:${row.start + 1}`, detail: row.texto, row })),
    { placeHolder: 'Explicação do bloco', matchOnDetail: true }
  );
  if (!choice) return;
  const change = sessions.changes(session, sessions.viewArg(key)).find((c) => c.caminho === choice.row.arquivo);
  if (change) await openFile(session, change);
  const editor = vscode.window.activeTextEditor;
  if (editor) {
    const range = new vscode.Range(choice.row.start, 0, choice.row.end, 0);
    editor.revealRange(range, vscode.TextEditorRevealType.InCenterIfOutsideViewport);
    editor.selection = new vscode.Selection(range.start, range.start);
  }
}

function base() {
  return sessions.defaultBase(vscode.workspace.getConfiguration('yabook').get('diffsDir'));
}

function folders() {
  return (vscode.workspace.workspaceFolders || []).map((f) => f.uri.fsPath);
}

function workspaceSessions() {
  const all = sessions.listSessions(base());
  return sessions.forWorkspace(all, folders());
}

function emptyUri(rel) {
  return vscode.Uri.from({ scheme: EMPTY, path: '/' + rel });
}

function viewTitle(key) {
  return key === 'sessao' ? 'sessão inteira' : key.replace('rodada-', 'rodada ');
}

// Abre a visão (sessão inteira, 'ultima' ou número da rodada) na aba única de vários diffs.
async function openSession(session, view = 'sessao') {
  const files = sessions.changes(session, view);
  const key = sessions.viewItems(session, view).key;
  if (!files.length) {
    vscode.window.showInformationMessage(`YABook: nenhuma alteração pendente (${viewTitle(key)}).`);
    return;
  }
  const resources = files.map((c) => {
    const current = vscode.Uri.file(c.depois || sessions.target(session, c.caminho));
    return [current, c.antes ? vscode.Uri.file(c.antes) : undefined, c.depois ? vscode.Uri.file(c.depois) : undefined];
  });
  const title = `YABook: ${path.basename(session.projeto)} · ${viewTitle(key)} (${files.length} arquivo${files.length > 1 ? 's' : ''})`;
  await vscode.commands.executeCommand('vscode.changes', title, resources);
  showExplanations(session, key);
}

async function openFile(session, change) {
  const left = change.antes ? vscode.Uri.file(change.antes) : emptyUri(change.caminho);
  const right = change.depois ? vscode.Uri.file(change.depois) : emptyUri(change.caminho);
  await vscode.commands.executeCommand('vscode.diff', left, right, `${change.caminho} (YABook: antes ↔ agora)`);
}

class SessionsTree {
  constructor() {
    this.changed = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.changed.event;
  }

  refresh() {
    this.changed.fire();
  }

  getTreeItem(node) {
    return node.item;
  }

  getChildren(node) {
    if (!node) {
      return workspaceSessions().map((session) => {
        const item = new vscode.TreeItem(sessions.label(session), vscode.TreeItemCollapsibleState.Collapsed);
        const explained = explain.load(session);
        const named = Boolean(sessions.title(session));
        item.description = [named && sessions.when(session), session.agente,
          explained && `${explained.blocos.length} explicação(ões)`].filter(Boolean).join(' · ');
        item.tooltip = `${sessions.label(session)}\n${session.projeto}\n${session.pasta}`;
        item.contextValue = 'sessao';
        item.iconPath = new vscode.ThemeIcon('history');
        return { item, session };
      });
    }
    if (!node.view && !node.change) {
      const rounds = [...(node.session.rodadas || [])].reverse();
      const views = [{ view: 'sessao', label: 'Sessão inteira', icon: 'files' }].concat(rounds.map((r) => ({
        view: r.numero, label: `Rodada ${r.numero}`, icon: 'debug-step-over',
        description: sessions.roundDescription(r),
      })));
      return views.map((v) => {
        const item = new vscode.TreeItem(v.label, vscode.TreeItemCollapsibleState.Collapsed);
        item.description = v.description;
        item.tooltip = v.description || v.label;
        item.contextValue = 'visao';
        const done = reviewLib.viewReviewed(reviewStore.get(), node.session, v.view);
        item.iconPath = new vscode.ThemeIcon(done ? 'pass' : v.icon);
        if (done) item.description = ['revisada', v.description].filter(Boolean).join(' · ');
        return { item, session: node.session, view: v.view };
      });
    }
    if (node.view !== undefined && !node.change) {
      return sessions.changes(node.session, node.view).map((change) => {
        const item = new vscode.TreeItem(path.basename(change.caminho), vscode.TreeItemCollapsibleState.None);
        item.description = `${change.estado} · ${path.dirname(change.caminho) === '.' ? '' : path.dirname(change.caminho)}`;
        item.tooltip = change.caminho;
        item.iconPath = new vscode.ThemeIcon(change.estado === 'novo' ? 'diff-added' : change.estado === 'removido' ? 'diff-removed' : 'diff-modified');
        item.command = { command: 'yabook.diff.abrirArquivo', title: 'Abrir diff', arguments: [node.session, change] };
        return { item, session: node.session, change };
      });
    }
    return [];
  }
}

async function pickSession() {
  const all = sessions.listSessions(base());
  const own = new Set(sessions.forWorkspace(all, folders()));
  const ordered = [...all.filter((s) => own.has(s)), ...all.filter((s) => !own.has(s))];
  if (!ordered.length) {
    vscode.window.showInformationMessage('YABook: nenhuma sessão de diff encontrada em ' + base());
    return;
  }
  const choice = await vscode.window.showQuickPick(
    ordered.map((s) => ({ label: sessions.label(s), description: [sessions.when(s), s.agente].filter(Boolean).join(' · '),
      detail: `${s.arquivos.length} arquivo(s) · ${s.projeto}`, session: s })),
    { placeHolder: 'Sessão de diff do YABook' }
  );
  if (choice) await openSession(choice.session, 'sessao');
}

function activate(context) {
  const syncTree = new SyncTree(vscode, () => {
    const state = syncController ? syncController.snapshot() : {};
    for (const component of Object.keys(syncOffline)) {
      if (syncOffline[component]) state[component] = { ...(state[component] || { status: 'pendente' }), offline: true };
    }
    return state;
  }, context.globalState);
  refreshSyncPanel = () => syncTree.changed.fire();
  // O sync do plugin instala cada versão numa pasta nova e apaga a anterior: os serviços localizam os scripts a cada uso.
  const syncScripts = () => yabook.findSyncScripts(settings().get('syncScriptsDir'));
  const memory = createMemoryService({ python: settings().get('python') || 'python3',
    scriptsDir: syncScripts, root: yabook.memoryRoot(configFile()) });
  const memoryTree = new MemoryTree(vscode, memory);
  const taskService = createTasksService({ python: settings().get('python') || 'python3',
    scriptsDir: syncScripts, configFile: configFile() });
  let uriHandler;
  tasksPanel = createTasksPanel(vscode, context, startTasks, (uri) => uriHandler.handleUri(uri));
  const renderMemory = createMemoryPanel(vscode, context, (id) => openTasks('?tarefa=' + encodeURIComponent(id)));
  const showMemory = async (title, action, includeOrigins = false) => {
    try {
      const value = await action();
      if (value === undefined) return;
      const origins = includeOrigins && value.id
        ? await taskService.cli('memorias', 'tarefas', value.id).catch(() => [])
        : [];
      renderMemory(title, value, origins);
    } catch (error) {
      vscode.window.showErrorMessage(`YABook: ${title}: ${error.message}`);
    }
  };
  const chooseTask = async (load) => {
    try {
      const tasks = await load();
      if (!tasks.length) return vscode.window.showInformationMessage('YABook: nenhuma tarefa encontrada.');
      const selected = await vscode.window.showQuickPick(tasks.map((item) => ({
        label: item.titulo || item.id, description: [item.numero && `@${item.numero}`, item.coluna].filter(Boolean).join(' · '), id: item.id,
      })), { placeHolder: 'Selecione uma tarefa' });
      if (!selected) return;
      const document = await vscode.workspace.openTextDocument({ language: 'markdown', content: tasksLib.markdown(await taskService.cli('show', selected.id)) });
      await vscode.window.showTextDocument(document, { preview: true });
    } catch (error) {
      vscode.window.showErrorMessage(`YABook: tarefas: ${error.message}`);
    }
  };
  const syncStatus = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  syncStatus.command = 'yabook.sincronizacao.focus';
  // Status bar: tarefa ativa e próximo passo; o sync só aparece em erro ou andamento (detalhe no tooltip).
  const syncInfo = { syncing: false, problem: false, detail: '' };
  let activeCard = null;
  const renderStatus = () => {
    const view = agoraLib.statusBar(activeCard, syncInfo);
    syncStatus.text = view.text;
    syncStatus.tooltip = view.tooltip;
  };
  refreshStatus = async () => {
    const id = tasksLib.activeId(tasksLib.tasksRoot(configFile()));
    try { activeCard = id ? (await taskService.cli('show', id)).data : null; } catch (error) { activeCard = null; }
    renderStatus();
  };
  renderStatus();
  syncStatus.show();
  refreshStatus();
  if (syncScripts()) {
    let notifiedExtension;
    let notifiedPlugin;
    syncController = syncLib.createCoordinator(syncLib.createServices({
      python: settings().get('python') || 'python3', scriptsDir: syncScripts,
      memoryRoot: yabook.memoryRoot(configFile()), configFile: configFile(), updatePlugin: true,
      updateExtension: () => extensionUpdater.updateExtension({ python: settings().get('python') || 'python3',
        editorVersion: vscode.version, codeExecutable: process.execPath, appRoot: vscode.env.appRoot,
        installedPath: context.extension.extensionPath, loadedVersion: context.extension.packageJSON.version,
        profile: settings().get('syncVSCodeProfile') }),
    }), (state) => {
      syncTree.observe(state);
      const entries = Object.values(state);
      syncInfo.syncing = entries.some((entry) => entry.status === 'sincronizando');
      syncInfo.problem = entries.some((entry) => ['erro', 'revisao'].includes(entry.status));
      syncInfo.detail = Object.entries(state).map(([name, entry]) => {
        return `${syncLabels[name]} · ${syncStatuses[entry.status]}`;
      }).join('\n');
      renderStatus();
      const updated = state.extensao?.result?.detail;
      if (updated?.reloadRequired && updated.version !== notifiedExtension) {
        notifiedExtension = updated.version;
        vscode.window.showInformationMessage(`YABook: extensão ${updated.version} instalada. Recarregue a janela para ativá-la.`);
      }
      const pluginResult = state.plugin?.result;
      if (pluginResult?.restartRequired && pluginResult !== notifiedPlugin) {
        notifiedPlugin = pluginResult;
        vscode.window.showInformationMessage('YABook: plugin atualizado. Recarregue o VS Code e abra nova sessão do agente para usar a atualização.');
        void offerBoardRestart();
      }
    });
  }
  if (settings().get('syncAutomatico') && syncController) {
    syncInitial = syncController.sync();
    const minutes = Math.max(1, Number(settings().get('syncIntervaloMinutos')) || 15);
    const timer = setInterval(() => {
      syncInitial = syncController.sync();
      syncInitial.then((state) => {
        for (const [component, entry] of Object.entries(state)) {
          if (syncLib.isSynchronized({ [component]: entry })) syncOffline[component] = false;
        }
        refreshSyncPanel();
      });
    }, minutes * 60000);
    context.subscriptions.push({ dispose: () => clearInterval(timer) });
  } else if (settings().get('syncAutomatico')) {
    syncInitial = Promise.resolve({ plugin: { status: 'erro', error: 'Scripts do YABook não encontrados' } });
    syncInfo.problem = true;
    syncInfo.detail = 'Scripts do YABook não encontrados';
    renderStatus();
  }
  const runSync = async (names) => {
    if (!syncController) {
      vscode.window.showWarningMessage('YABook: configure yabook.syncScriptsDir ou instale o plugin gerenciado.');
      return;
    }
    if (Object.values(syncController.snapshot()).some((entry) => entry.status === 'sincronizando')) {
      vscode.window.showInformationMessage('YABook: já existe uma sincronização em andamento.');
      return;
    }
    syncInitial = syncController.sync(names);
    await syncInitial;
  };
  context.subscriptions.push(syncStatus, syncTree.changed,
    vscode.window.registerTreeDataProvider('yabook.sincronizacao', syncTree),
    memoryTree.changed, vscode.window.registerTreeDataProvider('yabook.memoria', memoryTree),
    vscode.commands.registerCommand('yabook.memoria.buscar', async () => {
      const query = await vscode.window.showInputBox({ prompt: 'Buscar na memória' });
      if (!query?.trim()) return;
      await showMemory('busca', async () => {
        const found = await memory.cli('search', query.trim());
        const results = found.results || [];
        if (!results.length) {
          vscode.window.showInformationMessage('YABook: nenhuma memória encontrada.');
          return undefined;
        }
        const picked = await vscode.window.showQuickPick(results.map((item) => ({
          label: item.title || item.id, description: [item.kind, ...(item.scope || [])].filter(Boolean).join(' · '), id: item.id,
        })), { placeHolder: `${results.length} memória(s) encontradas`, matchOnDescription: true });
        return picked ? memory.cli('show', picked.id) : undefined;
      }, true);
    }),
    vscode.commands.registerCommand('yabook.memoria.abrir', (id) => id && showMemory('registro', () => memory.cli('show', id), true)),
    vscode.commands.registerCommand('yabook.memoria.atualizar', () => memoryTree.refresh()),
    vscode.commands.registerCommand('yabook.memoria.revisao', () => showMemory('revisão', async () => {
      const findings = await memory.cli('review');
      if (!findings.length) return findings;
      const picked = await vscode.window.showQuickPick(findings.map((item) => ({
        label: `${item.kind}: ${item.id || (item.ids || []).join(', ')}`, description: (item.reasons || []).join('; '), item,
      })), { placeHolder: 'Selecione uma pendência' });
      if (!picked) return undefined;
      if (picked.item.kind === 'pending_proposal') return memory.cli('pending', picked.item.id);
      return picked.item;
    })),
    vscode.commands.registerCommand('yabook.memoria.historico', () => showMemory('histórico', () => memory.cli('recent', '--limit', '25'))),
    vscode.commands.registerCommand('yabook.memoria.externas', () => showMemory('novidades externas', async () => {
      const curation = syncController?.snapshot().memoria?.result?.detail?.curation;
      if (!curation) throw new Error('Novidades ainda não verificadas nesta janela');
      return { candidates: curation.candidates || [], skipped_sources: curation.skipped_sources || [] };
    })),
    vscode.commands.registerCommand('yabook.memoria.estado', () => showMemory('estado local', () => memory.localState())),
    vscode.commands.registerCommand('yabook.tarefa.buscar', async () => {
      const query = await vscode.window.showInputBox({ prompt: 'Buscar tarefas' });
      if (query?.trim()) await chooseTask(async () => (await taskService.cli('search', query.trim())).tarefas || []);
    }),
    vscode.commands.registerCommand('yabook.tarefa.criar', async () => {
      if (!(await ensureInitialSync('tasks'))) return;
      try {
        const kind = await vscode.window.showQuickPick(CREATE_TYPES, { placeHolder: 'Tipo da nova tarefa' });
        if (!kind) return;
        const title = await vscode.window.showInputBox({ prompt: 'Título da nova tarefa' });
        if (!title?.trim()) return;
        const size = await vscode.window.showQuickPick(['1', '2', '3', '4', '5'], { placeHolder: 'Size (1 a 5)' });
        if (!size) return;
        const models = await taskService.cli('model');
        const modelo = kind === 'issue' && (await vscode.window.showQuickPick(['Issue', 'Issue pacote'], { placeHolder: 'Modelo da descrição' })) === 'Issue pacote'
          ? models.pacote : models.issue;
        // A descrição fica num documento aberto: erro de validação não perde o texto e permite nova tentativa.
        const document = await vscode.workspace.openTextDocument({ language: 'markdown', content: modelo + '\n' });
        await vscode.window.showTextDocument(document, { preview: false });
        for (;;) {
          const choice = await vscode.window.showInformationMessage(
            `YABook: preencha a descrição de "${title.trim()}" no documento aberto e clique em Criar tarefa.`, 'Criar tarefa', 'Cancelar');
          if (choice !== 'Criar tarefa') return;
          if (document.isClosed) return vscode.window.showWarningMessage('YABook: documento da descrição fechado; criação cancelada.');
          try {
            const created = await taskService.create({ tipo: kind, titulo: title, size: Number(size), descricao: document.getText(), modelo });
            vscode.window.showInformationMessage(`YABook: tarefa ${created.id} criada${created.aviso ? ` (${created.aviso})` : ''}.`);
            return;
          } catch (error) {
            vscode.window.showErrorMessage(`YABook: criação de tarefa: ${error.message}`);
          }
        }
      } catch (error) {
        vscode.window.showErrorMessage(`YABook: criação de tarefa: ${error.message}`);
      }
    }),
    vscode.commands.registerCommand('yabook.tarefa.recentes', () => chooseTask(() => taskService.cli('recent', '--limit', '25'))),
    vscode.commands.registerCommand('yabook.tarefa.perguntas', () => showMemory('perguntas', () => taskService.cli('review'))),
    vscode.commands.registerCommand('yabook.tarefa.responder', async () => {
      if (!(await ensureInitialSync('tasks'))) return;
      try {
        const review = await taskService.cli('review');
        const selected = await vscode.window.showQuickPick((review.perguntas || []).map((item) => ({
          label: item.titulo, description: item.numero ? `@${item.numero}` : item.id, id: item.id,
        })), { placeHolder: 'Selecione uma pergunta pendente' });
        if (!selected) return;
        const question = await taskService.cli('show', selected.id);
        if (!question.revision || question.data?.resposta) throw new Error('Pergunta já respondida ou revisão indisponível');
        const answer = await vscode.window.showInputBox({ prompt: `Resposta: ${selected.label}` });
        if (answer?.trim()) await showMemory('resposta', () => taskService.cli('answer', selected.id, answer.trim(), '--revision', question.revision));
      } catch (error) {
        vscode.window.showErrorMessage(`YABook: resposta: ${error.message}`);
      }
    }),
    vscode.commands.registerCommand('yabook.tarefa.proximoPasso', async () => {
      const id = tasksLib.activeId(tasksLib.tasksRoot(configFile()));
      if (!id) return vscode.window.showInformationMessage('YABook: nenhuma tarefa ativa.');
      if (!(await ensureInitialSync('tasks'))) return;
      try {
        const task = await taskService.cli('show', id);
        const value = await vscode.window.showInputBox({ prompt: 'Próximo passo da tarefa ativa', value: task.data?.proximo_passo || '' });
        if (value?.trim()) await showMemory('edição de tarefa', () => taskService.edit(id, 'proximo-passo', value.trim(), task.revision));
      } catch (error) {
        vscode.window.showErrorMessage(`YABook: edição de tarefa: ${error.message}`);
      }
    }),
    vscode.commands.registerCommand('yabook.tarefa.status', async () => {
      const id = tasksLib.activeId(tasksLib.tasksRoot(configFile()));
      if (!id) return vscode.window.showInformationMessage('YABook: nenhuma tarefa ativa.');
      if (!(await ensureInitialSync('tasks'))) return;
      try {
        const task = await taskService.cli('show', id);
        const summary = await taskService.cli('summary');
        const selected = await vscode.window.showQuickPick(Object.entries(summary.colunas || {}).map(([key, column]) => ({
          label: column.nome, description: column.papel, id: key,
        })), { placeHolder: 'Selecione a coluna da tarefa' });
        if (selected && selected.id !== task.data?.coluna) {
          await showMemory('alteração de status', () => taskService.edit(id, 'coluna', selected.id, task.revision));
        }
      } catch (error) {
        vscode.window.showErrorMessage(`YABook: alteração de status: ${error.message}`);
      }
    }),
    vscode.commands.registerCommand('yabook.sync.corrigir', async (item) => {
      const prompt = syncTree.repairPrompt(item?.component);
      if (prompt) {
        await vscode.env.clipboard.writeText(prompt);
        vscode.window.showInformationMessage('Prompt copiado');
      }
    }),
    vscode.commands.registerCommand('yabook.sync.executar', () => runSync()),
    vscode.commands.registerCommand('yabook.sync.componente', (item) => runSync([typeof item === 'string' ? item : item.component])),
    vscode.commands.registerCommand('yabook.sync.configurar', async () => {
      if (!settings().get('syncAutomatico')) {
        const choice = await vscode.window.showInformationMessage(
          'Ativar sincronização automática nesta máquina e confirmar o perfil padrão do VS Code? A rotina pode publicar alterações e atualizar a extensão.',
          { modal: true }, 'Ativar');
        if (choice === 'Ativar') {
          await settings().update('syncAutomatico', true, vscode.ConfigurationTarget.Global);
          await settings().update('syncVSCodeProfile', 'padrao', vscode.ConfigurationTarget.Global);
          const reload = await vscode.window.showInformationMessage('Recarregue a janela para iniciar a sincronização.', 'Recarregar');
          if (reload === 'Recarregar') await vscode.commands.executeCommand('workbench.action.reloadWindow');
        }
      } else {
        await settings().update('syncAutomatico', false, vscode.ConfigurationTarget.Global);
        const reload = await vscode.window.showInformationMessage('Recarregue a janela para interromper a sincronização automática.', 'Recarregar');
        if (reload === 'Recarregar') await vscode.commands.executeCommand('workbench.action.reloadWindow');
      }
    }));
  const tree = new SessionsTree();
  reviewStore = { get: () => context.globalState.get('yabook.revisadas', {}),
    save: (state) => context.globalState.update('yabook.revisadas', state) };
  const sessionsView = vscode.window.createTreeView('yabook.sessoes', { treeDataProvider: tree });
  onReviewChange = () => tree.refresh();
  const watcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(vscode.Uri.file(base()), '**/manifest.json'));
  const refresh = () => tree.refresh();
  const explanations = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(vscode.Uri.file(base()), '**/explain.json'));
  comments = vscode.comments.createCommentController('yabook.explicacoes', 'YABook: explicações');
  const help = new HelpTree();
  const taskTree = new TaskTree(memory);
  const completionStateKey = 'yabook.agora.conclusoesVistas';
  const completions = {
    get: () => context.globalState.get(completionStateKey, {}),
    mark: async (chat) => {
      const key = agoraLib.completionKey(chat);
      if (key) await context.globalState.update(completionStateKey, { ...completions.get(), [key]: chat.ts });
    },
  };
  const hideDemandsKey = 'yabook.agora.ocultarChamados';
  const hideDemands = () => context.globalState.get(hideDemandsKey, true);
  const reflectFilter = () => vscode.commands.executeCommand('setContext', hideDemandsKey, hideDemands());
  void reflectFilter();
  const removalsKey = 'yabook.agora.conversasRemovidas';
  const removals = {
    get: () => context.globalState.get(removalsKey, {}),
    set: (value) => context.globalState.update(removalsKey, value),
  };
  const retroKey = 'yabook.agora.retroAdiada';
  const agoraView = new AgoraView(() => taskService, completions, hideDemands, removals, {
    postponed: () => context.globalState.get(retroKey), postpone: (day) => context.globalState.update(retroKey, day),
  });
  const agoraRegistration = vscode.window.registerWebviewViewProvider('yabook.agora', agoraView);
  // O Codex pode gravar o fim apenas na transcrição, fora da pasta observada.
  const agoraTimer = setInterval(() => { void agoraView.refresh(); }, 10000);
  context.subscriptions.push(agoraRegistration, { dispose: () => clearInterval(agoraTimer) });
  const tasksRoot = tasksLib.tasksRoot(configFile());
  if (tasksRoot) {
    const taskWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(vscode.Uri.file(tasksRoot), '{local/ativa.json,local/sessoes/*,local/turnos/*.json,tarefas/*,rodadas/**}'));
    let pending = null;
    const refreshTask = () => {  // junta rajadas de eventos de arquivo numa única atualização
      clearTimeout(pending);
      pending = setTimeout(() => { taskTree.refresh(); agoraView.refresh(); if (refreshStatus) refreshStatus(); }, 400);
    };
    context.subscriptions.push(taskWatcher, taskWatcher.onDidCreate(refreshTask), taskWatcher.onDidChange(refreshTask), taskWatcher.onDidDelete(refreshTask));
  }
  const commandsTree = new CommandsTree();
  context.subscriptions.push(
    vscode.window.registerTreeDataProvider('yabook.ajuda', help),
    vscode.window.registerTreeDataProvider('yabook.comandos', commandsTree),
    vscode.window.registerTreeDataProvider('yabook.tarefa', taskTree),
    vscode.commands.registerCommand('yabook.agora.atualizar', () => { agoraView.refresh(); if (refreshStatus) refreshStatus(); }),
    vscode.commands.registerCommand('yabook.agora.abrir', (item) => {
      if (item?.task) return openTasks(`?tarefa=${encodeURIComponent(item.task)}`);
    }),
    ...['ocultarChamados', 'mostrarChamados'].map((action) =>
      vscode.commands.registerCommand(`yabook.agora.${action}`, async () => {
        await context.globalState.update(hideDemandsKey, action === 'ocultarChamados');
        await reflectFilter();
        agoraView.refresh();
      })),
    vscode.commands.registerCommand('yabook.agora.abrirNaCentral', async (item) => {
      if (item?.demandNumber && (await vscode.commands.getCommands(true)).includes(agoraLib.CENTRAL_COMMAND)) {
        await vscode.commands.executeCommand(agoraLib.CENTRAL_COMMAND, item.demandNumber);
      }
    }),
    vscode.commands.registerCommand('yabook.agora.conversa', async (chat) => {
      if (!await agoraLib.openConversation(vscode, chat)) return;
      await completions.mark(chat);
      agoraView.refresh();
    }),
    vscode.commands.registerCommand('yabook.tarefa.detalhes', openTaskDetails),
    vscode.commands.registerCommand('yabook.tarefa.site', () => {
      const id = tasksLib.activeId(tasksLib.tasksRoot(configFile()));
      return openTasks(id ? `?tarefa=${encodeURIComponent(id)}` : '');
    }),
    vscode.commands.registerCommand('yabook.tarefa.atualizar', () => taskTree.refresh()),
    vscode.commands.registerCommand('yabook.ajuda.abrir', openHelp),
    vscode.commands.registerCommand('yabook.ajuda.copiar', copyCommand),
    vscode.commands.registerCommand('yabook.comandos.abrir', openCommand),
    vscode.commands.registerCommand('yabook.comandos.escolher', pickCommand),
    vscode.commands.registerCommand('yabook.ajuda.atualizar', () => commandsTree.refresh()),
    vscode.commands.registerCommand('yabook.memoria.mapa', openMemoryMap),
    vscode.commands.registerCommand('yabook.tasks.site', () => openTasksInBrowser()),
    vscode.commands.registerCommand('yabook.tasks.aba', () => tasksPanel.open()),
    vscode.commands.registerCommand('yabook.tasks.recarregar', () => tasksPanel.reload()),
    vscode.commands.registerCommand('yabook.tasks.reiniciar', restartTasks),
    vscode.commands.registerCommand('yabook.tasks.calibracao', () => openTasks('?calibracao=1#ficha')),
    comments,
    explanations,
    explanations.onDidCreate(refresh),
    explanations.onDidChange(refresh),
    vscode.commands.registerCommand('yabook.diff.explicacoes', browseExplanations),
    vscode.commands.registerCommand('yabook.diff.limparExplicacoes', clearExplanations),
    watcher,
    watcher.onDidCreate(refresh),
    watcher.onDidChange(refresh),
    watcher.onDidDelete(refresh),
    sessionsView,
    vscode.commands.registerCommand('yabook.revisao.marcar', (node) => {
      if (!node || !node.session) return;
      reviewStore.save(reviewLib.mark(reviewStore.get(), node.session, node.view));
      onReviewChange();
    }),
    vscode.commands.registerCommand('yabook.revisao.marcarTudo', () => {
      reviewStore.save(reviewLib.markAll(reviewStore.get(), workspaceSessions()));
      onReviewChange();
    }),
    vscode.workspace.registerTextDocumentContentProvider(EMPTY, { provideTextDocumentContent: () => '' }),
    vscode.commands.registerCommand('yabook.diff.abrir', async () => {
      const [latest] = workspaceSessions();
      if (latest) await openSession(latest, 'sessao');
      else await pickSession();
    }),
    vscode.commands.registerCommand('yabook.diff.abrirRodada', async () => {
      const [latest] = workspaceSessions();
      if (latest) await openSession(latest, 'ultima');
      else await pickSession();
    }),
    vscode.commands.registerCommand('yabook.diff.abrirVisao', (node) => node && openSession(node.session, node.view)),
    vscode.commands.registerCommand('yabook.diff.escolher', pickSession),
    vscode.commands.registerCommand('yabook.diff.atualizar', refresh),
    vscode.commands.registerCommand('yabook.diff.abrirSessao', (node) => node && openSession(node.session, 'sessao')),
    vscode.commands.registerCommand('yabook.diff.abrirArquivo', openFile),
    vscode.window.registerUriHandler(uriHandler = {
      async handleUri(uri) {
        const params = new URLSearchParams(uri.query);
        if (uri.path === '/diff' && params.get('manifest')) {
          const session = sessions.readManifest(params.get('manifest'));
          if (!session) {
            vscode.window.showErrorMessage('YABook: manifesto de diff não encontrado: ' + params.get('manifest'));
            return;
          }
          refresh();
          await openSession(session, sessions.viewArg(params.get('visao') || 'sessao'));
        } else if (uri.path === '/conversa') {
          await agoraLib.openConversation(vscode, { agente: 'claude', conversa: params.get('id') });
        }
      },
    })
  );
}

function deactivate() {}

module.exports = { activate, deactivate };
