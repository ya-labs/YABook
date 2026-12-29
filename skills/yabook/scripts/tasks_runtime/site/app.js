// YABook Tasks: site local sem build. Lê o estado do servidor (ou o retrato
// embutido por `task board --output`) e atualiza por SSE quando os arquivos mudam.
"use strict";

const SNAPSHOT = window.YABOOK_SNAPSHOT || null;
const TOKEN = (document.querySelector('meta[name="yabook-token"]') || {}).content || "";
const app = { estado: null, view: null, cache: {}, anexosRascunho: {} };

// Utilidades ------------------------------------------------------------------
function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

// replaceChildren não aceita listas nem nulos: achata e filtra antes.
function fill(node, ...children) {
  node.replaceChildren(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function fmtDate(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}${y !== app.estado?.hoje?.slice(0, 4) ? "/" + y.slice(2) : ""}`;
}

function daysUntil(iso) {
  const today = new Date(app.estado.hoje + "T00:00:00");
  return Math.round((new Date(iso + "T00:00:00") - today) / 86400000);
}

// Telas com leitura própria: mostram na hora o último conteúdo e conferem por trás.
const KEPT = /^\/api\/(ficha|semana|plano|metricas|materiais|historico|estimativa|rotinas|revisoes)(\?|$)/;
const KEPT_AGE = 30000;  // nem toda origem avisa que mudou
const REFRESH_GAP = 8000, BACKGROUND_GAP = 30000;  // avisos seguidos de gravação viram uma releitura
const screens = new Map();  // caminho -> { data, text, mark, at, pending, started, error }
let screenReads = new Set();  // o que a tela atual pediu
let generation = 0;  // sobe a cada estado lido e a cada gravação desta página

// Depois de gravar, a tela mostra o que ficou: nada guardado vale, nem o lido durante a gravação.
function forgetScreens() {
  generation += 1;
  // o que já falhou fica: a tela continua com ele e o aviso precisa continuar
  for (const [path, entry] of screens) if (!entry.error) screens.delete(path);
}

function sendWrite(path, options) {
  forgetScreens();
  return fetch(path, options).finally(forgetScreens);
}

// Pedido igual em andamento atende os dois; o que começou antes de uma mudança não serve.
const reading = (entry) => entry.pending && entry.started === generation;

function readScreen(path, entry) {
  if (reading(entry)) return entry.pending;
  const mark = entry.started = generation;
  const mine = (async () => {
    const response = await fetch(path, { headers: { Accept: "application/json" } });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || response.statusText);
    // `lido_em` e afins mudam sem o conteúdo mudar: não redesenham
    const same = JSON.stringify(body, (key, value) => key === "lido_em" || key === "atualizado_em" ? undefined : value);
    if (mark < entry.mark) return { data: entry.data, changed: false };  // chegou depois de uma mais nova
    const changed = entry.text !== undefined && entry.text !== same;
    Object.assign(entry, { data: body, text: same, mark, at: Date.now(), error: null });
    return { data: body, changed };
  })().finally(() => { if (entry.pending === mine) entry.pending = null; });
  return (entry.pending = mine);
}

// Guarda no máximo 40 leituras: a mais antiga sai.
function keptEntry(path) {
  let entry = screens.get(path);
  if (!entry) {
    if (screens.size >= 40) screens.delete(screens.keys().next().value);
    screens.set(path, entry = {});
  }
  return entry;
}

// As outras abas da tela são lidas por trás, uma de cada vez, para o clique já achar o conteúdo. Ficam fora de
// `screenReads`: falha nelas não avisa nada na tela atual, e o clique pede de novo.
let ahead = null;
async function readAhead(view, paths) {
  if (ahead) return;
  ahead = view;
  try {
    for (const path of paths) {
      if (document.hidden || currentView() !== view) return;
      const entry = keptEntry(path);
      if (entry.data === undefined) await readScreen(path, entry);
    }
  } catch (error) { /* o clique na aba mostra o erro */ } finally { ahead = null; }
}

// O conteúdo guardado continua na tela, mas quem olha precisa saber que ele não pôde ser conferido.
function warnStale() {
  const failed = [...screenReads].map((path) => screens.get(path)).find((entry) => entry?.error);
  let warning = document.getElementById("leitura-falhou");
  if (!failed) return warning?.remove();
  if (!warning) {
    warning = h("p", { id: "leitura-falhou", class: "aviso erro leitura-falhou", role: "alert" });
    document.getElementById("conteudo").before(warning);
  }
  const at = new Date(failed.at).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", timeZone: "America/Sao_Paulo" });
  const text = `Não foi possível atualizar (${failed.error}). Você está vendo os dados lidos às ${at}.`;
  if (warning.textContent !== text) warning.textContent = text;
}

// render() devolve o foco, e o texto digitado fica em `app`: a tela inteira pode ser redesenhada.
function redrawKept() {
  if (!app.editando) return render(true);
}

// Confere o guardado por trás. Se falhar, avisa e tenta de novo, com espera crescente, enquanto a tela estiver à vista.
function rereadScreen(path, entry) {
  const view = currentView(), key = "tela:" + path;
  readScreen(path, entry).then((read) => {
    retryLater(key, false);
    warnStale();
    if (read.changed && currentView() === view) return redrawKept();
  }, (error) => {
    entry.error = error instanceof TypeError ? "o servidor não respondeu" : error.message;
    warnStale();
    retryLater(key, true, () => { if (screens.get(path) === entry && screenReads.has(path) && !document.hidden) rereadScreen(path, entry); });
  });
}

function rereadFailed() {
  if (document.hidden) return;
  for (const path of screenReads) if (screens.get(path)?.error) rereadScreen(path, screens.get(path));
}

async function api(path) {
  if (!SNAPSHOT && KEPT.test(path)) {
    const entry = keptEntry(path);
    screenReads.add(path);
    if (entry.data === undefined) return (await readScreen(path, entry)).data;
    if (!reading(entry) && (entry.error || entry.mark !== generation || Date.now() - entry.at > KEPT_AGE)) rereadScreen(path, entry);
    return entry.data;
  }
  if (SNAPSHOT) {
    const key = path.split("?")[0].replace("/api/", "");
    const map = { estado: SNAPSHOT.estado, semana: SNAPSHOT.semana, ficha: SNAPSHOT.ficha, historico: SNAPSHOT.historico };
    if (key in map) return map[key];
    if (key.startsWith("tarefa/")) return snapshotTask(decodeURIComponent(key.slice(7)));
    throw new Error("Indisponível na cópia estática");
  }
  const response = await fetch(path, { headers: { Accept: "application/json" } });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || response.statusText);
  return body;
}

function snapshotTask(id) {
  const resumo = app.estado.tarefas.find((t) => t.id === id);
  const data = { ...resumo, relatorio_conclusao: SNAPSHOT.relatorios_conclusao?.[id] };
  return { data, body: "", resumo, referencias: {}, filhos: app.estado.tarefas.filter((t) => t.pai === id),
    horas: SNAPSHOT.horas_por_tarefa && (SNAPSHOT.horas_por_tarefa[id] ?? {}) };
}

// Componentes compartilhados --------------------------------------------------
const ICONS = {
  github: '<path fill="currentColor" d="M8 0c4.42 0 8 3.58 8 8a8.013 8.013 0 0 1-5.45 7.59c-.4.08-.55-.17-.55-.38 0-.27.01-1.13.01-2.2 0-.75-.25-1.23-.54-1.48 1.78-.2 3.65-.88 3.65-3.95 0-.88-.31-1.59-.82-2.15.08-.2.36-1.02-.08-2.12 0 0-.67-.22-2.2.82-.64-.18-1.32-.27-2-.27-.68 0-1.36.09-2 .27-1.53-1.03-2.2-.82-2.2-.82-.44 1.1-.16 1.92-.08 2.12-.51.56-.82 1.28-.82 2.15 0 3.06 1.86 3.75 3.64 3.95-.23.2-.44.55-.51 1.07-.46.21-1.61.55-2.33-.66-.15-.24-.6-.83-1.23-.82-.67.01-.27.38.01.53.34.19.73.9.82 1.13.16.45.68 1.31 2.69.94 0 .67.01 1.3.01 1.49 0 .21-.15.45-.55.38A7.995 7.995 0 0 1 0 8c0-4.42 3.58-8 8-8Z"/>',
  pausa: '<path d="M5.5 3.5v9M10.5 3.5v9" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
  conversa: '<path d="M2 3h12v8H7l-3 2.5V11H2z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>',
  lista: '<path d="M2.5 4h11M2.5 8h11M2.5 12h11" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  fila: '<path d="M2 3.5h7M2 8h4.5M2 12.5h4.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="m9.5 7 4.5 3-4.5 3z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>',
  bandeira: '<path d="M3.5 14.5v-13M3.5 2.5h8.2l-1.8 3 1.8 3H3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/>',
  sino: '<path d="M4 11V7a4 4 0 0 1 8 0v4l1.5 1.5h-11zM6.5 13.5a1.5 1.5 0 0 0 3 0" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round"/>',
  busca: '<circle cx="7" cy="7" r="4.75" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M10.5 10.5 14 14" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  ajuda: '<g fill="none" stroke="currentColor" stroke-width="1.4"><circle cx="8" cy="8" r="6"/><path d="M6.3 5.7a1.8 1.8 0 0 1 3.5.6c0 1.4-1.8 1.4-1.8 2.8M8 11v1" stroke-linecap="round"/></g>',
  painel: '<rect x="1.5" y="2.5" width="13" height="11" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M6 2.5v10.5M3.5 5v6" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  usuario: '<circle cx="8" cy="5" r="2.5" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M3 14v-1a5 5 0 0 1 10 0v1" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>',
  camadas: '<path d="m8 1.5 6.5 3.8L8 9 1.5 5.3zM2 8.5 8 12l6-3.5M2 11.5 8 15l6-3.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" stroke-linecap="round"/>',
  tarefa: '<rect x="2.5" y="2.5" width="11" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="m5 8 2 2 4-4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>',
  seta: '<path d="M2.5 8h10M9 4.5 12.5 8 9 11.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>',
  descer: '<path d="M8 2.5v10M4.5 9 8 12.5 11.5 9" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>',
  olho: '<path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8Z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/><circle cx="8" cy="8" r="2" fill="none" stroke="currentColor" stroke-width="1.3"/>',
  "olho-fechado": '<path d="M2.5 6.5C4 8.5 5.8 9.5 8 9.5s4-1 5.5-3M4.6 8.7 3.4 10.4M8 9.5v2M11.4 8.7l1.2 1.7" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  editar: '<path d="m10.5 2.5 3 3M3 10l8.5-8.5 3 3L6 13l-4 1z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>',
  copiar: '<rect x="5.5" y="5.5" width="8" height="8" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M10.5 3V2H2v8.5h1" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>',
  check: '<path d="m3 8 3 3 7-7" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>',
  alerta: '<path d="m8 1.8 6.4 11.4H1.6zM8 6v3M8 11v.2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round"/>',
  grafico: '<path d="M2 14h12" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M4.25 11.5V8M8 11.5V4M11.75 11.5V6.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
  alvo: '<circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.3"/><circle cx="8" cy="8" r="2.8" fill="none" stroke="currentColor" stroke-width="1.3"/>',
  laptop: '<rect x="3" y="2.5" width="10" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M1 13h14M5 10.5 4 13m7-2.5 1 2.5" fill="none" stroke="currentColor" stroke-width="1.3"/>',
  livro: '<path d="M8 3.2C5 1.5 2 2.5 2 2.5v11s3-1 6 .7c3-1.7 6-.7 6-.7v-11s-3-1-6 .7zm0 0v11" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/>',
  fixar: '<path d="M5.5 1.75h5l-.75 4.5 2.5 2.5v1.5h-8.5v-1.5l2.5-2.5zM8 10.25v4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round"/>',
  filtro: '<path d="M2 3h12L9.5 8.5V13l-3-1.5v-3z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/>',
  salvar: '<path d="M2 2h10l2 2v10H2zM5 2v4h6V2M5 14V9h6v5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/>',
  desfazer: '<path d="M5.5 3 2 6.5 5.5 10M2 6.5h7a4 4 0 0 1 0 8" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>',
  etiqueta: '<path d="M2 2h5l7 7-5 5-7-7z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/><circle cx="5" cy="5" r="1" fill="currentColor"/>',
  clipe: '<path d="m6.1 8.9 4.2-4.3a1.4 1.4 0 0 1 2 2l-5.5 5.5a2.7 2.7 0 1 1-3.8-3.8l5.8-5.8" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>',
  corrente: '<path d="M6 5H4a3 3 0 0 0 0 6h2m4-6h2a3 3 0 0 1 0 6h-2M5 8h6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  escala: '<path d="M3.5 13V9M8 13V6M12.5 13V3" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
  campos: '<path d="M2 4h12M2 12h12" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/><rect x="5" y="2" width="3" height="4" rx="1" fill="var(--bg)" stroke="currentColor" stroke-width="1.3"/><rect x="9" y="10" width="3" height="4" rx="1" fill="var(--bg)" stroke="currentColor" stroke-width="1.3"/>',
  relacoes: '<path d="M8 5v3M3 11V8h10v3" fill="none" stroke="currentColor" stroke-width="1.3"/><rect x="6" y="1" width="4" height="4" rx="1" fill="none" stroke="currentColor" stroke-width="1.3"/><rect x="1" y="11" width="4" height="4" rx="1" fill="none" stroke="currentColor" stroke-width="1.3"/><rect x="11" y="11" width="4" height="4" rx="1" fill="none" stroke="currentColor" stroke-width="1.3"/>',
  aberto: '<circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="8" cy="8" r="1.75" fill="currentColor"/>',
  fechado: '<circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="m5.25 8.25 1.9 1.9 3.6-3.9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>',
  arquivado: '<circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="m3.6 12.4 8.8-8.8" stroke="currentColor" stroke-width="1.5"/>',
  pergunta: '<path d="M2.75 3.5h10.5v7.25H8.5L5.5 13.25v-2.5H2.75z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>',
  hoje: '<circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 1v1.5M8 13.5V15M1 8h1.5M13.5 8H15M3 3l1 1M12 12l1 1M3 13l1-1M12 4l1-1" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  quadro: '<rect x="1.75" y="2.75" width="12.5" height="10.5" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M6 2.75v10.5M10 2.75v10.5" stroke="currentColor" stroke-width="1.5"/>',
  epicos: '<path d="M2.5 3.5h11M5 8h8.5M7.5 12.5h6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><circle cx="2.75" cy="8" r=".9" fill="currentColor"/><circle cx="5.25" cy="12.5" r=".9" fill="currentColor"/>',
  anotacao: '<path d="M3 2h7l3 3v9H3zM10 2v3h3M5.5 8h5M5.5 11h3.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round"/>',
  prazos: '<rect x="1.75" y="2.75" width="12.5" height="11.5" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M1.75 6.25h12.5M5 1v3M11 1v3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  semana: '<rect x="1.75" y="1.75" width="12.5" height="12.5" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M1.75 6h12.5M6 6v8.25" stroke="currentColor" stroke-width="1.5"/>',
  ficha: '<circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 4.5V8l2.5 1.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  historico: '<path d="M2.25 8a5.75 5.75 0 1 0 1.7-4.1M2 2.25v2.5h2.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M8 5v3.25l2 1.25" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  mais: '<circle cx="3" cy="8" r="1.25" fill="currentColor"/><circle cx="8" cy="8" r="1.25" fill="currentColor"/><circle cx="13" cy="8" r="1.25" fill="currentColor"/>',
  fechar: '<path d="m3.5 3.5 9 9m0-9-9 9" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  cadeado: '<rect x="3" y="7" width="10" height="7.25" rx="1.25" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M5.25 7V5a2.75 2.75 0 0 1 5.5 0v2" fill="none" stroke="currentColor" stroke-width="1.5"/>',
  calendario: '<rect x="2" y="3" width="12" height="11" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M2 6.5h12M5.5 1.5v3M10.5 1.5v3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  repo: '<path d="M3 2.75A1.75 1.75 0 0 1 4.75 1h8.5v11.5H4.75A1.75 1.75 0 0 0 3 14.25zM3 14.25A1.75 1.75 0 0 0 4.75 16h8.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>',
  sol: '<circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 1v1.5M8 13.5V15M1 8h1.5M13.5 8H15M3 3l1 1M12 12l1 1M3 13l1-1M12 4l1-1" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  lua: '<path d="M13.5 9.5A5.75 5.75 0 0 1 6.5 2.5a5.75 5.75 0 1 0 7 7Z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>',
  auto: '<circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 1.75v12.5A6.25 6.25 0 0 0 8 1.75Z" fill="currentColor"/>',
};

function icon(name, cls) {
  const span = document.createElement("span");
  span.className = "icone" + (cls ? " " + cls : "");
  span.style.display = "inline-flex";
  span.innerHTML = `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">${ICONS[name] || ""}</svg>`;
  return span;
}

function label(tipo) {
  return (app.estado.rotulos || {})[tipo] || tipo;
}

function columnName(id) {
  const column = (effectiveState().colunas || []).find((c) => c.id === id);
  return column ? column.nome : id;
}

function roleOf(id) {
  const column = app.estado.colunas.find((c) => c.id === id);
  return column ? column.papel : "";
}

function pill(text, color, extra = {}) {
  return h("span", { class: `selo cor-${color || "gray"}`, title: extra.title || null }, extra.icon ? icon(extra.icon) : null, text);
}

function switchInput(text, checked, onchange) {
  return h("label", { class: "switch" }, h("span", {}, text), h("input", { type: "checkbox", role: "switch", checked, onchange }),
    h("span", { class: "switch-trilho", "aria-hidden": "true" }));
}

function issueRef(task) {
  const first = (task.issue || [])[0];
  if (!first) return null;
  const forge = /^(https?:\/\/[\w.-]+(?::\d+)?(?:\/[\w.-]+)+)\/issues\/(\d+)$/.exec(first);
  if (forge) {
    // A URL identifica a issue do Gitea; na tela, vale o nome do repositório.
    const path = forge[1].split("/").slice(-2);
    return { repo: path[1], repository: forge[1], number: forge[2], full: first, url: first,
      name: path.join("/"), short: `${path[1]}#${forge[2]}` };
  }
  const [repository, number] = first.split("#");
  const url = /^[\w.-]+\/[\w.-]+$/.test(repository) && /^\d+$/.test(number)
    ? `https://github.com/${repository}/issues/${number}` : null;
  return { repo: repository.split("/").pop(), repository, number, full: first, url, name: repository, short: first };
}

function stateIcon(task) {
  if (task.tipo === "pergunta") return icon("pergunta", "estado-pergunta");
  const [name, , symbol] = LEVEL[task.nivel] || LEVEL.tarefa;
  const state = task.papel === "concluido" ? "fechado" : task.papel === "arquivado" ? "arquivado" : "aberto";
  const title = name[0].toUpperCase() + name.slice(1) + " · " + columnName(task.coluna);
  const node = icon(symbol, "estado-" + state);
  node.setAttribute("role", "img");
  node.setAttribute("aria-label", title);
  node.setAttribute("title", title);
  return node;
}

function completedTitleIcon(task) {
  return task.papel === "concluido" && task.tipo !== "pergunta" ? icon("fechado", "titulo-concluido") : null;
}

function origin(task) {
  const tag = task.numero ? `@${task.numero} · ` : "";
  return tag + originText(task);
}

function originText(task) {
  const ref = issueRef(task);
  if (ref) return `${ref.repo} #${ref.number}`;
  const own = task.demanda ? ["demanda", task.demanda] : task.projeto && task.tipo === "projeto" ? ["projeto", task.projeto] : null;
  if (own) return `${label(own[0])} ${own[1]}`;
  return label(task.tipo);
}

const LEVEL = { epico: ["épico", "purple", "epicos"], historia: ["história", "blue", "livro"], tarefa: ["tarefa", "gray", "tarefa"] };

function badges(task, options = {}) {
  const items = [];
  if (options.status) items.push(h("span", { class: "selo neutro forte", title: "Status" }, h("span", { class: `status papel-${task.papel}` }), columnName(task.coluna)));
  if (task.nivel && !options.semNivel) items.push(pill(LEVEL[task.nivel][0], LEVEL[task.nivel][1]));
  const ref = issueRef(task);
  if (task.size && options.compacto && !options.semSize) items.push(sizeNumber(task));
  if (task.codigo && (!ref || task.codigo !== ref.full) && !options.semCodigo) {
    items.push(pill(task.codigo, "blue", { title: task.pessoal ? "Código" : "Código na ficha", icon: "repo" }));
  }
  if (task.pessoal && !options.semPessoal) items.push(pill("pessoal", "pink", { title: "Sem numeração da empresa" }));
  if (task.prazo && !CLOSED.includes(task.papel) && !options.semPrazo) {
    const days = daysUntil(task.prazo);
    items.push(pill(fmtDate(task.prazo), days < 0 ? "red" : days <= 2 ? "orange" : "gray", { icon: "calendario", title: "Prazo" }));
  }
  if (task.aguardando && !CLOSED.includes(task.papel)) items.push(waitingPill(task));
  if (task.perguntas_abertas && !options.compacto) items.push(pill(`${task.perguntas_abertas} pergunta${task.perguntas_abertas > 1 ? "s" : ""}`, "blue", { icon: "pergunta" }));
  if (task.confidencial === "disponivel" && (!options.compacto || options.confidencial)) items.push(pill("Confidencial", "red", { icon: "cadeado", title: "Referência confidencial disponível nesta máquina" }));
  if (task.confidencial === "bloqueado" && (!options.compacto || options.confidencial)) items.push(pill("Confidencial", "red", { icon: "cadeado", title: "Base confidencial ausente nesta máquina" }));
  if (!options.semPai && task.pai) {
    const parent = (effectiveState().tarefas || []).find((t) => t.id === task.pai);
    if (parent) {
      const pref = issueRef(parent);
      items.push(h("span", { class: "selo neutro forte", title: "Faz parte de" }, stateIcon(parent),
        parent.titulo + (pref ? ` #${pref.number}` : "")));
    }
  }
  if (task.papel === "concluido" && task.atualizada && !options.semData) items.push(h("span", { class: "selo neutro" }, "Concluída: " + fmtDate(task.atualizada)));
  return items;
}

function waitingDays(task) {
  return task.aguardando_desde ? Math.max(0, -daysUntil(task.aguardando_desde)) : 0;
}

function waitingPill(task) {
  const days = waitingDays(task);
  return pill(`Aguardando · ${task.aguardando}${days ? ` · ${days}d` : ""}`, days >= 3 ? "orange" : "yellow",
    { icon: "ficha", title: `Aguardando desde ${fmtDate(task.aguardando_desde || app.estado.hoje)}` });
}

// Apresentação do quadro e do calendário: no celular, lista e agenda por padrão.
const NARROW = () => matchMedia("(max-width: 760px)").matches;
function calendarMode() { return pref("prazos.modo", NARROW() ? "agenda" : "mes"); }

const MAX_SEGMENTS = 20;

// Fração "feitas / total" e uma linha tracejada com um traço por história; os concluídos ficam preenchidos.
// Acima de MAX_SEGMENTS os traços não cabem no card: a barra fica contínua.
function segments(done, total, kind = "histórias") {
  const long = total > MAX_SEGMENTS;
  return h("div", { class: "progresso", title: `${done} de ${total} ${kind} concluídas` },
    h("span", { class: "progresso-fracao" }, `${done} ${long ? "de" : "/"} ${total}`),
    total ? h("div", { class: long ? "barra-progresso" : "tracos-progresso", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(total), "aria-valuenow": String(done),
      "aria-label": `${done} de ${total} ${kind} concluídas` },
      long ? h("i", { style: `width:${100 * done / total}%` })
        : Array.from({ length: total }, (_, i) => h("i", { class: i < done ? "feito" : null }))) : null);
}

function epicProgress(task) {
  const epic = (app.estado.epicos || []).find((e) => e.id === task.id);
  if (epic) return epic.historias ? segments(epic.concluidas, epic.historias) : null;
  if (task.nivel !== "historia") return null;
  const children = work(app.estado).filter((t) => t.pai === task.id && t.nivel === "tarefa" && t.papel !== "arquivado");
  return children.length ? segments(children.filter((t) => t.papel === "concluido").length, children.length, "tarefas") : null;
}

const CHANGE_DATE = new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "America/Sao_Paulo" });
const CHANGE_FULL = new Intl.DateTimeFormat("pt-BR", { dateStyle: "short", timeStyle: "short", timeZone: "America/Sao_Paulo" });

function changeStamp(task) {
  const value = Date.parse(task.atualizada || task.criada || "");
  return Number.isFinite(value) ? value : null;
}

function changeText(stamp, now = Date.now()) {
  if (stamp === null) return "Última alteração: sem registro";
  const age = now - stamp;
  let text;
  if (age >= 0 && age < 60000) text = "agora";
  else if (age >= 60000 && age < 3600000) {
    const minutes = Math.floor(age / 60000);
    text = `há ${minutes} minuto${minutes === 1 ? "" : "s"}`;
  } else if (age >= 3600000 && age < 86400000) {
    const hours = Math.floor(age / 3600000);
    text = `há ${hours} hora${hours === 1 ? "" : "s"}`;
  } else {
    const full = CHANGE_DATE.format(stamp);
    text = full.slice(-4) === CHANGE_DATE.format(now).slice(-4) ? full.slice(0, 5) : full;
  }
  return "Última alteração: " + text;
}

function lastChange(task) {
  const stamp = changeStamp(task);
  return h(stamp === null ? "span" : "time", { class: "card-atualizada",
    datetime: stamp === null ? null : new Date(stamp).toISOString(),
    "data-updated": stamp,
    title: stamp === null ? "Data de alteração não registrada" : "Última alteração: " + CHANGE_FULL.format(stamp),
  }, icon("historico"), h("span", { class: "card-atualizada-texto" }, changeText(stamp)));
}

function refreshChangeTimes() {
  if (document.hidden) return;
  if (app.view === "documentos" && app.docs?.dia && app.docs.dia !== docDay()) render(true);  // "hoje" virou "ontem"
  // A página que mudou com a aba oculta só conta como vista agora, com a aba na frente.
  if (app.view === "documentos" && app.docs?.aberta && app.docs.pagina?.caminho === app.docs.aberta) docSeen(app.docs.pagina);
  const now = Date.now();
  document.querySelectorAll("time.card-atualizada[data-updated]").forEach((node) => {
    const text = changeText(Number(node.dataset.updated), now);
    const label = node.querySelector(".card-atualizada-texto");
    if (label.textContent !== text) label.textContent = text;
  });
  document.querySelectorAll("[data-agente-ts]").forEach((node) => {
    const text = agentAgo(node.dataset.agenteTs, now);
    if (node.textContent !== text) node.textContent = text;
  });
}

// Atividade dos agentes (`rounds.by_task`): estado da conversa por tarefa, sem custo de token.
const AGENT_NAMES = { claude: "Claude", codex: "Codex" };
const AGENT_STATES = { trabalhando: "trabalhando", "precisa de voce": "precisa de você", aguardando: "aguardando", terminou: "trabalhou" };

function agentName(value) {
  return AGENT_NAMES[value] || value || "Agente";
}

function agentAgo(ts, now = Date.now()) {
  const stamp = Date.parse(ts || "");
  if (!Number.isFinite(stamp)) return "";
  const minutes = Math.max(0, Math.floor((now - stamp) / 60000));
  if (minutes < 1) return "agora";
  if (minutes < 60) return `há ${minutes} min`;
  if (minutes < 1440) return `há ${Math.floor(minutes / 60)} h`;
  return `há ${Math.floor(minutes / 1440)} d`;
}

function agentState(chat) {
  const state = AGENT_STATES[chat.estado] || chat.estado;
  return chat.estado === "aguardando" && chat.aguardando ? `${state} ${chat.aguardando}` : state;
}

function stateClass(value) {
  return "estado-" + String(value || "terminou").replace(/\s+/g, "-");
}

// Trabalhando conta desde o início do turno; os outros estados, desde a última rodada.
function chatSince(chat) {
  return chat.turno_desde || chat.ts;
}

function taskChats(task) {
  return (app.conversas || {})[task.id] || [];
}

// `$n` da conversa (#737): rótulo com a máquina quando o número se repete entre máquinas.
function agentRef(chat) {
  return chat.agente_rotulo || (chat.agente_id ? `$${chat.agente_id}` : "");
}

// Chave do agente da conversa; sem `$n`, a própria conversa.
function agentKey(chat) {
  return chat.agente_chave || agentRef(chat) || `${chat.agente}:${chat.conversa}`;
}

// Conversas agrupadas por agente, na ordem do servidor (trabalhando primeiro), com os provedores de cada um.
function chatAgents(chats) {
  const groups = [];
  for (const chat of chats) {
    const key = agentKey(chat);
    let group = groups.find((item) => item.chave === key);
    if (!group) groups.push(group = { chave: key, ref: agentRef(chat), chat, provedores: [] });
    const name = agentName(chat.agente);
    if (!group.provedores.includes(name)) group.provedores.push(name);
  }
  return groups;
}

// "$1 · Claude + Codex · trabalhando há 2 min"; com outros agentes na mesma tarefa, "+1".
function agentBadge(task) {
  const chats = taskChats(task);
  if (!chats.length) return null;
  const groups = chatAgents(chats);
  const { chat, ref, provedores } = groups[0];  // o servidor põe as que estão trabalhando primeiro
  const timed = chat.estado === "trabalhando" || chat.estado === "terminou";
  const title = chats.map((c) => [`${[agentRef(c), agentName(c.agente)].filter(Boolean).join(" · ")} · ${agentState(c)} ${agentAgo(chatSince(c))}`.trim(),
    c.titulo_chat, c.resultado, c.proxima_etapa ? "Próxima etapa: " + c.proxima_etapa : null].filter(Boolean).join("\n")).join("\n\n");
  const key = chat.agente_chave || (chat.agente_id ? `$${chat.agente_id}` : null);
  const open = key && !SNAPSHOT ? (e) => { e.stopPropagation(); openAgent(key, "card"); } : null;
  return h("span", { class: `card-agente ${stateClass(chat.estado)}` + (open ? " clicavel" : ""), title: open ? title + "\n\nClique para abrir a ficha do agente" : title,
    role: open ? "button" : "img", tabindex: open ? "0" : null, "aria-label": title, onclick: open,
    onkeydown: open ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(e); } } : null },
    h("span", { class: "agente-ponto", "aria-hidden": "true" }),
    h("span", { class: "card-agente-texto" }, ref ? h("strong", { class: "agente-numero" }, ref + " · ") : null,
      `${provedores.join(" + ")} · ${agentState(chat)}`,
      timed ? [" ", h("span", { "data-agente-ts": chatSince(chat) }, agentAgo(chatSince(chat)))] : null),
    groups.length > 1 ? h("span", { class: "card-agente-mais" }, `+${groups.length - 1}`) : null);
}

function activityKey(conversas) {
  return JSON.stringify(Object.entries(conversas || {}).map(([id, chats]) => [id, chats.map((c) => [c.agente, c.conversa, c.estado, c.ts, c.aguardando, agentRef(c)])]));
}

// Busca a atividade; redesenha só quando ela mudou e ninguém está editando.
async function loadActivity(redraw = true) {
  if (SNAPSHOT) return;
  let conversas;
  try {
    conversas = (await api("/api/conversas")).conversas || {};
  } catch (error) {
    return;  // sem atividade o quadro segue igual
  }
  const changed = activityKey(conversas) !== activityKey(app.conversas);
  app.conversas = conversas;
  if (changed && redraw && app.estado && !app.editando) await render();
}

async function copyResume(id, button) {
  try {
    const response = await fetch("/api/retomar/" + encodeURIComponent(id), { headers: { Accept: "application/json", "X-YABook-Token": TOKEN } });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || response.statusText);
    await copy(body.texto, button);
  } catch (error) {
    announce("Falha ao montar o contexto: " + error.message);
  }
}

// Uso por modelo (#949): turnos e tokens somados dos turnos da tarefa ou do agente.
const COMPACT = new Intl.NumberFormat("pt-BR", { notation: "compact", maximumFractionDigits: 1 });
const tokenSum = (item) => ["entrada", "cache_leitura", "cache_escrita", "saida"].reduce((sum, key) => sum + (item?.[key] || 0), 0);

function roundUsage(round) {
  if (!round.tokens) return h("span", { class: "vazio rodada-uso" }, " · sem dado");
  const t = round.tokens;
  return h("span", { class: "vazio rodada-uso", title: `Entrada ${t.entrada || 0}, cache lido ${t.cache_leitura || 0}, cache escrito ${t.cache_escrita || 0}, saída ${t.saida || 0}` },
    ` · ${round.modelo || "modelo desconhecido"} · ${COMPACT.format(tokenSum(t))} tokens, saída ${COMPACT.format(t.saida || 0)}`);
}

function modelUsageSection(usage) {
  if (!usage || (!usage.total?.turnos && !usage.sem_dado)) return null;
  const cell = (value) => h("td", { class: "num" }, COMPACT.format(value || 0));
  const row = (label, item) => h("tr", {}, h("td", {}, label), h("td", { class: "num" }, String(item.turnos || 0)),
    cell(item.entrada), cell(item.cache_leitura), cell(item.cache_escrita), cell(item.saida), cell(tokenSum(item)));
  return h("section", { class: "caixa uso-modelos" },
    h("header", {}, icon("grafico"), h("h3", {}, "Uso por modelo")),
    h("div", { class: "tabela-rolagem" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Modelo", "Turnos", "Entrada", "Cache lido", "Cache escrito", "Saída", "Total"]
        .map((label, index) => h("th", index ? { class: "num" } : {}, label)))),
      h("tbody", {}, usage.modelos.map((item) => row(item.modelo || "modelo desconhecido", item)),
        usage.modelos.length > 1 ? row(h("strong", {}, "Total"), usage.total) : null))),
    usage.sem_dado ? h("p", { class: "vazio" }, `${usage.sem_dado} ${usage.sem_dado === 1 ? "turno" : "turnos"} sem dado de uso.`) : null);
}

// Ficha: estado atual e rodadas de cada conversa, com o contexto de retomada para outro agente.
function chatsSection(task, detail) {
  const live = taskChats(task);
  const same = (a, b) => a.agente === b.agente && a.conversa === b.conversa;
  const rows = (detail.conversas || []).map((chat) => ({ ...chat, vivo: live.find((c) => same(c, chat)) }));
  for (const chat of live) {
    if (!rows.some((row) => same(row, chat))) rows.unshift({ agente: chat.agente, conversa: chat.conversa, rodadas: [], vivo: chat });
  }
  if (!rows.length) return null;
  return h("div", { class: "caixa conversas-agente", id: "painel-conversas" },
    h("header", {}, icon("historico"), h("h3", {}, "Conversas"),
      !SNAPSHOT && TOKEN ? h("span", { class: "direita" }, h("button", { class: "botao pequeno", type: "button",
        title: "Copia o card, as rodadas e o fim das conversas desta máquina para continuar em outro agente",
        onclick: (e) => copyResume(task.id, e.currentTarget) }, icon("copiar"), "Copiar contexto para retomar")) : null),
    rows.map((chat) => {
      const ts = chat.vivo ? chatSince(chat.vivo) : chat.ultima_rodada;
      const machine = chat.maquina || chat.vivo?.maquina;
      return h("div", { class: "conversa-agente" },
        h("div", { class: "conversa-cabecalho " + stateClass(chat.vivo?.estado) },
          h("span", { class: "agente-ponto", "aria-hidden": "true" }),
          chat.vivo && agentRef(chat.vivo) ? (SNAPSHOT ? h("strong", { class: "agente-numero" }, agentRef(chat.vivo))
            : h("button", { class: "link agente-numero", type: "button", title: "Abrir a ficha do agente",
              onclick: () => openAgent(chat.vivo.agente_chave || `$${chat.vivo.agente_id}`, "tarefa") }, agentRef(chat.vivo))) : null,
          h("strong", {}, agentName(chat.agente)),
          h("span", {}, chat.vivo ? agentState(chat.vivo) : "trabalhou"),
          ts ? h("span", { class: "vazio", "data-agente-ts": ts, title: when(ts) }, agentAgo(ts)) : null,
          chat.vivo?.titulo_chat ? h("span", { class: "vazio conversa-titulo" }, "· " + chat.vivo.titulo_chat) : null,
          machine ? h("span", { class: "vazio" }, "· " + machine) : null),
        chat.rodadas.length ? h("ul", { class: "conversa-rodadas" }, chat.rodadas.map((round) => h("li", {},
          h("span", { class: "vazio" }, (when(round.ts).split(" ")[1] || "") + " "), round.resultado || "(sem resultado)",
          roundUsage(round),
          round.proxima_etapa ? h("span", { class: "conversa-proxima" }, icon("seta"), round.proxima_etapa) : null)))
          : h("p", { class: "vazio conversa-vazia" }, "Primeiro turno em andamento; a rodada aparece quando ele terminar."));
    }));
}

function card(task, options = {}) {
  const editable = app.editando && task.tipo !== "pergunta";
  const signal = (name, title, text) => h("span", { class: "sinal", role: "img", "aria-label": title, title }, icon(name), text || null);
  const tasks = effectiveState().tarefas;
  const parent = task.pai ? tasks.find((t) => t.id === task.pai) : null;
  const issue = issueRef(task);
  const demand = cardCode(task, tasks, "demanda");
  const deadline = CLOSED.includes(task.papel) ? null : task.prazo;
  const remaining = deadline ? daysUntil(deadline) : null;
  const lean = Boolean(options.enxuto);  // no Quadro e no épico: o conteúdo é o de cardBody
  return h("div", { class: `card papel-${task.papel}` + (task.nivel === "epico" ? " card-epico" : "") + (deadline && remaining < 0 ? " prazo-vencido" : "") + (task.editado ? " editado" : "") + (lean ? " card-enxuto" : ""), role: "button", tabindex: "0", "data-id": task.id,
    title: [task.titulo, task.descricao, changeText(changeStamp(task))].filter(Boolean).join("\n\n"),
    draggable: editable ? "true" : null,
    ondragstart: editable ? (e) => { app.dragId = task.id; e.dataTransfer.setData("text/plain", task.id); e.dataTransfer.effectAllowed = "move"; e.currentTarget.classList.add("arrastando"); } : null,
    ondragend: editable ? () => { app.dragId = null; clearDrop(); document.querySelectorAll(".arrastando").forEach((n) => n.classList.remove("arrastando")); } : null,
    onclick: () => openTask(task.id), onkeydown: (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openTask(task.id); }
    } },
    lean ? cardBody(task, tasks) : [
      // Card completo: identificadores no topo, depois título e rótulos.
      // Próximo passo, descrição e última alteração ficam no painel (e no título ao passar o mouse).
      h("header", { class: "card-rodape card-topo" },
        h("span", { class: "card-identificadores" },
          h("span", { class: "card-chave" }, stateIcon(task), cardKey(task, issue, demand)), inheritedRepository(task, tasks)),
        h("span", { class: "card-sinais" },
          task.pessoal ? signal("usuario", "Pessoal") : null,
          task.confidencial ? signal("cadeado", task.confidencial === "disponivel" ? "Referência confidencial disponível nesta máquina" : "Base confidencial ausente nesta máquina") : null,
          task.perguntas_abertas ? signal("pergunta", `${task.perguntas_abertas} perguntas abertas`, String(task.perguntas_abertas)) : null),
        deadline ? h("time", { class: "card-prazo" + (remaining < 0 ? " vencida" : remaining <= 2 ? " proxima" : ""),
          datetime: deadline, title: "Prazo: " + fullDate(deadline) },
          icon("ficha"), `${deadline.slice(8, 10)}/${deadline.slice(5, 7)}`) : null),
      h("div", { class: "card-titulo" }, completedTitleIcon(task), task.titulo),
      cardMeta(task, parent, options, demand, tasks),
      epicProgress(task)]);
}

const CARD_DATE = new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "short", timeZone: "UTC" });
const FULL_DATE = new Intl.DateTimeFormat("pt-BR", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

// Data curta nas listas ("27 nov"; ano só quando difere do atual); a completa fica no title e no detalhe.
function cardDate(day) {
  const date = new Date(day + "T12:00:00Z");
  const short = CARD_DATE.format(date).replace(/\s*de\s*/, " ").replace(".", "");
  return day.slice(0, 4) === String(new Date().getFullYear()) ? short : `${short} ${day.slice(0, 4)}`;
}

function fullDate(day) {
  return FULL_DATE.format(new Date(day + "T12:00:00Z"));
}

function cardCode(task, tasks, kind) {
  const seen = new Set();
  let current = task;
  while (current && !seen.has(current.id)) {
    if (current[kind]) return current[kind];
    seen.add(current.id);
    current = current.pai ? tasks.find((item) => item.id === current.pai) : null;
  }
  return null;
}

const taskIndexes = new WeakMap();

function taskIndex(tasks) {
  if (!taskIndexes.has(tasks)) taskIndexes.set(tasks, new Map(tasks.map((task) => [task.id, task])));
  return taskIndexes.get(tasks);
}

// Assunto do card (#892): o próprio ou o do ancestral mais próximo, como em tree.py; fora do cadastro, não conta.
function cardSubject(task, tasks) {
  const index = taskIndex(tasks), seen = new Set();
  for (let current = task; current && !seen.has(current.id); current = index.get(current.pai)) {
    const subject = current.assunto && (app.estado?.assuntos || []).find((item) => item.id === current.assunto);
    if (subject) return { ...subject, dono: current };
    seen.add(current.id);
  }
  return null;
}

// Outros assuntos em que o próprio card mexe, como em tree.py: sem herança e sem repetir o principal.
function secondarySubjects(task, tasks) {
  if (!task.assuntos_secundarios?.length) return [];
  const main = cardSubject(task, tasks)?.id;
  return task.assuntos_secundarios.filter((id) => id !== main)
    .map((id) => (app.estado?.assuntos || []).find((item) => item.id === id)).filter(Boolean);
}

// Rótulo que filtra o quadro pelo próprio valor; com o filtro ativo, o clique limpa.
function boardFilterBadge(className, title, name, value, content) {
  const active = pref("quadro." + name, "") === value;
  const button = boardCardAction(className, `${title} · ${active ? "Remover filtro" : "Filtrar"}`,
    () => applyBoardFilter(name, active ? "" : value), content);
  button.setAttribute("aria-pressed", String(active));
  return button;
}

// Rótulo do assunto: no quadro, o clique filtra; no modo Editar, abre a lista para trocar; no painel, só mostra.
// Sem assuntos cadastrados, nada aparece.
function subjectBadge(task, tasks, className = "card-assunto") {
  if (!app.estado?.assuntos?.length || task.tipo === "pergunta") return null;
  const current = cardSubject(task, tasks), owner = current?.dono;
  const title = !current ? "Sem assunto" : `Assunto: ${current.nome}`
    + (owner.id === task.id ? "" : `, herdado de ${[owner.numero ? `@${owner.numero}` : "", owner.titulo].filter(Boolean).join(" ")}`);
  const content = [icon("etiqueta"), h("span", { class: "card-pai-numero" }, current?.nome || "Sem assunto")];
  const cls = className + (current ? "" : " sem-assunto");
  if (className !== "card-assunto") return h("span", { class: cls, role: "img", title, "aria-label": title }, content);
  if (!app.editando) return boardFilterBadge(cls, title, "assunto", current?.id || "-", content);
  const button = boardCardAction(cls, `${title} · Trocar`, () => openSubjectMenu(button, task, tasks), content);
  button.setAttribute("aria-haspopup", "true");
  return button;
}

function secondaryBadges(task, tasks, className = "card-assunto") {
  if (task.tipo === "pergunta") return [];
  return secondarySubjects(task, tasks).map((item) => {
    const title = `Também mexe em: ${item.nome}`, cls = className + " secundario";
    const content = h("span", { class: "card-pai-numero" }, `+ ${item.nome}`);
    return app.editando || className !== "card-assunto" ? h("span", { class: cls, role: "img", title, "aria-label": title }, content)
      : boardFilterBadge(cls, title, "assunto", item.id, content);
  });
}

const WORK_TYPES = [["ideia", "Ideia"], ["feature", "Feature"], ["correcao", "Correção"], ["estudo", "Estudo"]];
const workTypeName = (value) => WORK_TYPES.find(([key]) => key === value)?.[1];

function workTypeBadge(task, className = "card-trabalho") {
  const name = workTypeName(task.tipo_trabalho);
  if (!name) return null;
  const title = `Tipo de trabalho: ${name}`;
  return app.editando || className !== "card-trabalho" ? h("span", { class: className, role: "img", title, "aria-label": title }, name)
    : boardFilterBadge(className, title, "tipoTrabalho", task.tipo_trabalho, name);
}

// Card sem issue que o filtro de repositório trouxe por um ancestral: mostra de onde vem.
function inheritedRepository(task, tasks) {
  const wanted = app.view === "quadro" && !task.issue?.length && pref("quadro.repositorio", "");
  if (!wanted) return null;
  const index = taskIndex(tasks), seen = new Set([task.id]);
  for (let owner = index.get(task.pai); owner && !seen.has(owner.id); owner = index.get(owner.pai)) {
    const ref = (owner.issue || []).find((item) => taskRepositories({ issue: [item] }).includes(wanted));
    if (ref) {
      const from = { epico: "pelo épico", historia: "pela história" }[owner.nivel] || "pelo pai";
      const { repo, name } = issueRef({ issue: [ref] });
      const title = `${name}, ${from} ${[owner.numero ? `@${owner.numero}` : "", owner.titulo].filter(Boolean).join(" ")}`;
      return h("span", { class: "card-repositorio-herdado", title }, `${repo}, ${from}`);
    }
    seen.add(owner.id);
  }
  return null;
}

function openSubjectMenu(anchor, task, tasks) {
  const parent = taskIndex(tasks).get(task.pai), inherited = parent && cardSubject(parent, tasks);
  const own = cardSubject(task, tasks)?.dono.id === task.id ? task.assunto : null;
  const option = (value, text) => h("button", { type: "button", class: "botao", "aria-pressed": String(value === own),
    onclick: () => { menu.remove(); if (value !== own) setSubject(task.id, value); } },
    value === own ? icon("check") : null, text);
  const menu = openCardMenu(anchor, {}, "menu-assunto", app.estado.assuntos.map((item) => option(item.id, item.nome)),
    option(null, inherited ? `Seguir o pai: ${inherited.nome}` : "Sem assunto"));
}

async function setSubject(id, value) {
  if (app.salvando) return;
  draftField(id, "assunto", value);
  await render();
  document.querySelector(`.card[data-id="${id}"] .card-assunto`)?.focus({ preventScroll: true });
}

function codeBadge(kind, code, task, tasks) {
  const owner = sheetTask({ tipo: kind, codigo: code, tarefas: [task.id] }, tasks);
  const isProject = kind === "projeto";
  const title = `${isProject ? "Projeto" : "Chamado"} ${code}`;
  const content = [icon(isProject ? "camadas" : "etiqueta"), h("span", { class: "card-pai-numero" }, String(code))];
  const cls = `card-${kind}`;
  if (app.view === "quadro" && String(task.codigo) === String(code)) {
    return boardCodeAction(task, cls, code, content);
  }
  return owner && owner.id !== task.id
    ? h("button", { class: cls, type: "button", title: `${title} · Abrir ${owner.titulo}`,
      "aria-label": `${title} · Abrir ${owner.titulo}`,
      onclick: (e) => { e.stopPropagation(); openTask(owner.id); }, onkeydown: (e) => e.stopPropagation() }, content)
    : h("span", { class: cls, role: "img", title, "aria-label": title }, content);
}

function compactGithubCode(code) {
  return String(code ?? "").replace(/^([\w.-]{8,})(\/[\w.-]+(?:#\d+)?)$/, (_, owner, suffix) => owner.slice(0, 4) + "..." + suffix);
}

// O rodapé omite os códigos já exibidos nos rótulos.
function cardKey(task, ref, demand) {
  const inBadge = [demand, task.nivel === "epico" ? task.projeto : null]
    .some(code => code && String(task.codigo) === String(code));
  const code = ref?.full || (inBadge ? null : task.codigo);
  const displayCode = compactGithubCode(ref?.short || code);
  const number = task.numero ? `@${task.numero}` : null;
  if (app.view === "quadro") {
    if (ref?.number) {
      const { repository, number: issue, url } = ref;
      const repo = repository.toLowerCase();
      const active = pref("quadro.repositorio", "") === repo;
      const repoButton = boardHideAction("card-codigo",
        active ? `Remover filtro do repositório ${repository}` : `Filtrar repositório ${repository} com as filhas`,
        () => applyBoardFilter("repositorio", active ? "" : repo),
        repository.startsWith("http") ? ref.repo : compactGithubCode(repository), "repositoriosOcultos", repo);
      repoButton.setAttribute("aria-pressed", String(active));
      return [
        h("span", { class: "card-repositorio" }, repoButton,
          url ? h("a", { class: "card-issue", href: url, target: "_blank", rel: "noopener noreferrer",
            title: `Abrir ${ref.full}`, "aria-label": `Abrir ${ref.full}`,
            onclick: (event) => event.stopPropagation(), onkeydown: (event) => event.stopPropagation() }, "#" + issue)
            : h("span", { class: "card-issue" }, "#" + issue)),
        number ? boardCodeAction(task, "card-numero", number, number) : null,
      ];
    }
    if (!code && !number) return h("span", { class: "card-codigo" }, label(task.tipo));
    return [
      boardCodeAction(task, "card-codigo", code || number, displayCode || number),
      code && number ? boardCodeAction(task, "card-numero", number, number) : null,
    ];
  }
  if (!code) return h("span", { class: "card-codigo" }, number || label(task.tipo));
  return [h("span", { class: "card-codigo", title: ref?.full || (displayCode !== String(code) ? code : null) }, displayCode),
    number ? h("span", { class: "card-numero" }, number) : null];
}

function dependencyLabel(task) {
  return task?.numero ? `@${task.numero}` : task?.titulo;
}

function pendingDependencies(task, tasks) {
  if (!task.dependencias?.length) return [];
  const index = new Map(tasks.map(t => [t.id, t]));
  return (task.dependencias || []).map(id => index.get(id) || { id, titulo: id })
    .filter(target => target.papel !== "concluido");
}

function dependencyRows(task, tasks, goTo) {
  const index = new Map(tasks.map(t => [t.id, t]));
  const render = id => {
    const target = index.get(id);
    return h("div", { class: "relacao" }, icon("relacoes"),
      target && target.papel !== "arquivado"
        ? goTo(target, [target.numero ? `@${target.numero}` : null, target.titulo].filter(Boolean).join(" · "))
        : h("span", { class: "vazio" }, (dependencyLabel(target) || id) + " · indisponível"));
  };
  const refs = task.dependencias || [];
  const dependents = tasks.filter(t => (t.dependencias || []).includes(task.id));
  return [
    refs.length ? [h("span", { class: "vazio" }, "Dependências"), refs.map(render)] : null,
    dependents.length ? [h("span", { class: "vazio" }, "Bloqueia"), dependents.map(t => render(t.id))] : null,
  ];
}

function completionBadge(task) {
  if (task.papel !== "concluido") return null;
  const label = task.motivo_conclusao === "repassada" ? `Repassada · ${task.repassada_para}`
    : task.motivo_conclusao === "cancelada" ? "Cancelada" : "";
  return label ? h("span", { class: "selo neutro" }, label) : null;
}

function dependencyBadge(task, tasks) {
  const pending = pendingDependencies(task, tasks);
  if (!pending.length) return null;
  const target = pending[0];
  const title = "Depende de " + pending.map(dependencyLabel).join(", ");
  const content = [icon("relacoes"),
    h("span", { class: "card-pai-numero" }, pending.length === 1 ? "Depende de " + dependencyLabel(target) : "Depende de " + pending.length)];
  return pending.length === 1 && target.papel && target.papel !== "arquivado"
    ? h("button", { class: "card-dependencia", type: "button", title,
      onclick: (e) => { e.stopPropagation(); openTask(target.id); }, onkeydown: (e) => e.stopPropagation() }, content)
    : h("span", { class: "card-dependencia", title }, content);
}

function prioritySeal(task) {
  return app.editando && task.tipo !== "pergunta" && !CLOSED.includes(task.papel) ? prioritySelect(task) : priorityBadge(task);
}

// Coordenador dono do card: o servidor manda o id em `task.dono`; nome, cor e ícone vêm da frente. Sem dono, ou com
// um id que nenhuma frente tem, o card fica sem a linha do alto.
const frontId = (entry) => entry.id.split(":")[0];  // os planos extras de uma frente saem como `frente:plano`

function cardOwner(task) {
  return (task.dono && (effectiveState().frentes || []).find((front) => frontId(front) === task.dono)) || null;
}

function ownerSeal(front) {
  const name = shortFront(front.nome);
  return h("span", { class: "card-frente", role: "img", title: `Coordenador ${name}`, "aria-label": `Coordenador ${name}`, ...frontColor(front) },
    agentIcon({ ...front, papel: "coordenador" }, 20), h("span", { class: "frente-nome" }, name));
}

// Ícone de plano: um alvo, aonde o trabalho quer chegar. Grade 24, traço 1,75, como os ícones dos coordenadores.
function planIcon() {
  const box = h("span", { class: "plano-icone", "aria-hidden": "true" });
  box.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><path d="M12 12h.01" stroke-width="2.5"/></svg>';
  return box;
}

// Plano com rótulo, do dono do card, logo depois do coordenador. O clique filtra.
function planChip(task, owner) {
  const plan = owner && boardPlans(effectiveState()).find((item) => item.rotulo && frontId(item) === task.dono
    && item.itens.some((entry) => entry.id === task.id));
  if (!plan) return null;
  const number = /-(\d+)$/.exec(plan.rotulo)?.[1], name = plan.titulo || plan.rotulo;
  const title = `${shortFront(plan.nome)} · plano ${number}: ${name}`;
  // "$112: núcleo e skill" mostra "Núcleo e skill". No card confidencial sem a base, o nome fica só no balão.
  const rest = name.replace(/^\$\d+:\s*/, "");
  const text = task.confidencial === "bloqueado" ? plan.rotulo : rest ? rest[0].toUpperCase() + rest.slice(1) : name;
  return boardCardAction("card-plano-nome", title, () => filterByPlan(plan.id), planIcon(), h("span", { class: "plano-nome" }, text));
}

// Repositório (sem o dono) e número. O clique abre a issue; o clique direito e Shift+F10 filtram ou ocultam o repositório.
function issueLine(task, ref) {
  if (!ref) return null;
  const github = !ref.repository.startsWith("http") || ref.repository.includes("//github.com/");
  const content = [icon(github ? "github" : "repo"), h("span", { class: "card-agente-texto" }, `${ref.repo} #${ref.number}`)];
  const focus = `issue:${task.id}`;  // o foco volta à linha quando os dados se atualizam
  const line = ref.url ? h("a", { class: "card-issue-linha", "data-focus": focus, href: ref.url, target: "_blank", rel: "noopener noreferrer", title: ref.full,
      "aria-label": `Abrir ${ref.full}`, onclick: (e) => e.stopPropagation() }, content)
    : h("span", { class: "card-issue-linha", "data-focus": focus, title: ref.full, tabindex: "0", onclick: (e) => e.stopPropagation() }, content);
  const repo = ref.repository.toLowerCase();
  const openMenu = (event) => {
    event.preventDefault();
    event.stopPropagation();
    const active = pref("quadro.repositorio", "") === repo;
    const option = (text, action) => h("button", { type: "button", class: "botao", onclick: () => { menu.remove(); action(); } }, text);
    const menu = openCardMenu(line, event, "",
      option(active ? "Remover filtro do repositório" : "Filtrar este repositório", () => applyBoardFilter("repositorio", active ? "" : repo)),
      option("Ocultar", () => {
        const hidden = hiddenBoardValues("repositoriosOcultos");
        hidden.add(repo);
        applyBoardFilter("repositoriosOcultos", JSON.stringify([...hidden]));
        document.querySelector(".quadro-ocultas summary")?.focus();
      }));
  };
  line.addEventListener("contextmenu", openMenu);
  line.addEventListener("keydown", (event) => {
    event.stopPropagation();  // Enter no link não abre o card junto
    if (isMenuKey(event)) openMenu(event);
  });
  return line;
}

// Prazo só entra quando pesa: vencido ou a até 7 dias.
const DUE_DAYS = 7;
function dueSeal(task) {
  if (!task.prazo || CLOSED.includes(task.papel)) return null;
  const days = daysUntil(task.prazo);
  if (days > DUE_DAYS) return null;
  const date = `${task.prazo.slice(8, 10)}/${task.prazo.slice(5, 7)}`;
  return h("time", { class: "card-prazo" + (days < 0 ? " vencida" : days <= 2 ? " proxima" : ""), datetime: task.prazo,
    title: "Prazo: " + fullDate(task.prazo) }, icon("ficha"), days < 0 ? `venceu ${date}` : days === 0 ? "vence hoje" : `vence ${date}`);
}

// Escada de cinco degraus no lugar das três barras.
function sizeSteps(size) {
  const box = document.createElement("span");
  box.innerHTML = `<svg class="escada" viewBox="0 0 18 12" aria-hidden="true">${[4, 6, 8, 10, 12].map((alt, i) =>
    `<rect x="${i * 3.8}" y="${12 - alt}" width="2.8" height="${alt}" rx=".8"${i < size ? "" : ' class="vazio"'}/>`).join("")}</svg>`;
  return box.firstChild;
}

// Tamanho no Quadro: o número de sempre com a escada na frente.
function sizeSeal(task) {
  const node = sizeNumber(task);
  node.prepend(sizeSteps(task.size));
  return node;
}

// Conteúdo do card no Quadro: de quem (alto), título, situação (só quando há) e quanto (pé).
function cardBody(task, tasks) {
  const owner = cardOwner(task), ref = issueRef(task);
  const number = task.numero ? `@${task.numero}` : null;
  const demand = cardCode(task, tasks, "demanda");
  // Código com "/" é repositório: toma o lugar do plano e fica no detalhe.
  const code = !ref && task.codigo && !String(task.codigo).includes("/") && ![String(number), String(demand)].includes(String(task.codigo)) ? task.codigo : null;
  const level = task.tipo === "pergunta" || task.nivel === "epico" || task.nivel === "historia" ? stateIcon(task) : null;
  const key = h("span", { class: "card-chave" }, level,
    code ? boardCodeAction(task, "card-codigo", code, code) : null,
    number ? boardCodeAction(task, "card-numero", number, number) : null,
    number || code ? null : h("span", { class: "card-codigo" }, label(task.tipo)));
  const chat = taskChats(task)[0];  // o servidor põe quem está trabalhando primeiro
  const agent = chat && ["trabalhando", "precisa de voce"].includes(chat.estado) ? agentBadge(task) : null;
  const issue = issueLine(task, ref), plan = planChip(task, owner);  // dependência fica no detalhe
  const foot = [prioritySeal(task), dueSeal(task), demand ? codeBadge("demanda", demand, task, tasks) : null,
    task.size ? sizeSeal(task) : null].filter(Boolean);
  // Pé só com o tamanho e uma linha de situação: o tamanho sobe para a direita dela, sem pé vazio.
  const risen = !!issue !== !!agent && foot.length === 1 && !!task.size ? foot.pop() : null;
  // Sem coordenador não há linha do alto: nível, código e número vão para o canto do título, no mesmo lugar dos outros cards.
  return [
    owner ? h("header", { class: "card-rodape card-topo" }, ownerSeal(owner), plan, key) : null,
    h("div", { class: "card-titulo" }, owner ? null : key, completedTitleIcon(task), task.titulo),
    issue || agent ? h("div", { class: "card-situacao" + (risen ? " com-tamanho" : "") }, issue, agent, risen) : null,
    foot.length ? h("div", { class: "card-pe" + (!task.prioridade && [1, 2].includes(task.prioridade_regra?.valor) ? " alta-herdada" : "") }, foot) : null,
    task.nivel === "epico" ? epicProgress(task) : null,
  ].filter(Boolean);
}

function cardMeta(task, parent, options, demand = null, tasks = []) {
  const lines = [], selos = [], avisos = [];
  const priority = prioritySeal(task);
  if (priority) selos.push(priority);
  if (task.size) selos.push(sizeNumber(task, true));
  // Card encerrado sem assunto não ganha o rótulo: não há o que organizar nele.
  const subject = !CLOSED.includes(task.papel) || cardSubject(task, tasks) ? subjectBadge(task, tasks) : null;
  if (subject) selos.push(subject);
  selos.push(...secondaryBadges(task, tasks));
  const workType = workTypeBadge(task);
  if (workType) selos.push(workType);
  selos.unshift(...planBadges(task));
  const completion = completionBadge(task);
  if (completion) selos.push(completion);
  for (const [amount, label, symbol] of [
    [task.documentos_total, "documento", "clipe"], [task.anexos_total, "anexo", "clipe"], [task.links_total, "link", "corrente"],
  ]) {
    if (amount > 0) {
      const title = `${amount} ${label}${amount === 1 ? "" : "s"}`;
      selos.push(h("span", { class: `card-${label}s`, role: "img", title, "aria-label": title },
        icon(symbol), String(amount)));
    }
  }
  if (options.status) lines.push(h("span", { class: "card-status", title: "Status" }, h("span", { class: `status papel-${task.papel}` }), columnName(task.coluna)));
  if (task.papel === "concluido" && doneStamp(task)) {
    const day = doneStamp(task).slice(0, 10);
    lines.push(h("span", { class: "card-data", title: "Concluída em " + fullDate(day) }, "Concluída em " + cardDate(day)));
  }
  // Rodada de ajuste a partir da segunda (a primeira entrega é a rodada 1).
  if (task.rodada > 1 && !CLOSED.includes(task.papel)) {
    avisos.push(h("span", { class: "card-rodada", title: `Rodada ${task.rodada} de ajuste: ${task.rodada - 1} retorno(s) da validação` },
      icon("seta"), h("span", {}, `Rodada ${task.rodada}`)));
  }
  let parentCode = null;
  if (parent && !options.semPai) {
    const parentIssue = issueRef(parent)?.full;
    const code = [parent.codigo, parent.projeto, parent.demanda]
      .find((value) => value && value !== parentIssue && !String(value).includes("#"));
    parentCode = String(code) === String(demand) ? null : code;
    const displayCode = compactGithubCode(parentCode);
    const parentTitle = displayCode && displayCode !== String(parentCode) ? `${parent.titulo} · ${parentCode}` : parent.titulo;
    const parentLabel = [parent.numero ? `@${parent.numero}` : null, displayCode].filter(Boolean).join(" · ") || parent.titulo;
    selos.push(boardCardAction("card-pai", (app.view === "quadro" ? "Filtrar pelo pai " : "Abrir ") + parentTitle,
      () => app.view === "quadro" ? applyBoardFilter("pai", parent.id) : openTask(parent.id),
      icon(parent.nivel === "epico" ? "epicos" : "relacoes"),
      h("span", { class: "card-pai-numero" }, parentLabel)));
  }
  if (demand) selos.push(codeBadge("demanda", demand, task, tasks));
  const project = cardCode(task, tasks, "projeto");
  const ownEpicProject = task.nivel === "epico" && task.projeto;
  if (project && (ownEpicProject || (String(parentCode) !== String(project)
    && (issueRef(task) || String(task.codigo) !== String(project))))) {
    selos.push(codeBadge("projeto", project, task, tasks));
  }
  const dependency = dependencyBadge(task, tasks);
  if (dependency) selos.push(dependency);
  if (task.aguardando && !CLOSED.includes(task.papel)) {
    const days = waitingDays(task);
    const waitTitle = `Aguardando: ${task.aguardando} (desde ${fmtDate(task.aguardando_desde || app.estado.hoje)}${days ? ` · ${days}d` : ""})`;
    selos.push(h("span", { class: "card-espera" + (days >= 3 ? " longa" : ""), role: "img", title: waitTitle, "aria-label": waitTitle },
      icon("ficha")));
  }
  const age = CLOSED.includes(task.papel) ? 0 : statusAge(task);
  if (age >= 1) {
    const ageTitle = `No status atual há ${age} dia${age === 1 ? "" : "s"}`;
    selos.push(h("span", { class: "card-idade" + (age >= 7 ? " longa" : ""), role: "img", title: ageTitle, "aria-label": ageTitle }, `${age}d`));
  }
  const agent = agentBadge(task);  // acima do Size: é o que mais muda no card
  if (agent) lines.push(h("div", { class: "card-selos" }, agent));
  if (selos.length) lines.push(h("div", { class: "card-selos" }, selos));
  if (avisos.length) lines.push(h("div", { class: "card-selos" }, avisos));
  return lines.length ? h("div", { class: "card-meta" }, lines) : null;
}

const PRIORITIES = [1, 2, 3, 4, 5];

function priorityTitle(value) {
  return `Prioridade ${value}` + ({ 1: ", mais urgente", 5: ", menos urgente" }[value] || "");
}

// A do card prevalece; sem ela, a calculada pelo servidor (`tree.priority`): defeito ou herança do épico.
const effectivePriority = (task) => task.prioridade || task.prioridade_regra?.valor || null;

function priorityReason(task) {
  return priorityTitle(effectivePriority(task)) + (task.prioridade ? "" : ` · pela regra: ${task.prioridade_regra.motivo}`);
}

function priorityBadge(task) {
  const value = effectivePriority(task);
  if (!value) return null;
  const title = priorityReason(task);
  return h("span", { class: `card-prioridade prioridade-${value}` + (task.prioridade ? "" : " pela-regra"), role: "img", title, "aria-label": title },
    icon("bandeira"), `P${value}`);
}

const noPriorityLabel = (task, fallback) => task.prioridade_regra ? `P${task.prioridade_regra.valor} pela regra` : fallback;

// Modo Editar: marca vários cards sem abrir a tarefa. O arraste do card pausa sobre o seletor.
function prioritySelect(task) {
  const drag = (on) => (e) => { const node = e.currentTarget.closest(".card"); if (node) node.draggable = on; };
  const stop = (e) => e.stopPropagation();
  return h("select", { class: `card-prioridade card-prioridade-editar prioridade-${task.prioridade || 0}`,
    title: "Prioridade: P1 é a mais urgente", "aria-label": `Prioridade de ${task.titulo}`,
    onclick: stop, onkeydown: stop, onpointerenter: drag(false), onpointerleave: drag(true),
    onchange: (e) => {
      e.stopPropagation();
      draftPriority(task.id, Number(e.target.value) || null);
      render();
      // Na ordem por prioridade o card muda de lugar; o foco acompanha e a coluna não rola.
      document.querySelector(`.card[data-id="${task.id}"] .card-prioridade-editar`)?.focus({ preventScroll: true });
    } },
    h("option", { value: "" }, noPriorityLabel(task, "Prioridade")),
    PRIORITIES.map((n) => h("option", { value: String(n), selected: task.prioridade === n }, `P${n}`)));
}

// Voltar ao valor gravado retira a mudança do rascunho.
const draftPriority = (id, value) => draftField(id, "prioridade", value);

function draftField(id, name, value) {
  if (app.salvando) return;
  const original = app.estado.tarefas.find((t) => t.id === id);
  if ((original[name] || null) !== value) { draftTask(id, { [name]: value }); return; }
  if (!app.rascunho.tarefas[id]) return;
  delete app.rascunho.tarefas[id].campos[name];
  dropEmptyEntry(id);
  persistDraft();
}

function dropEmptyEntry(id) {
  const entry = app.rascunho.tarefas[id];
  if (!entry) return;
  const extras = Object.keys(entry).some((key) => !["revision", "campos", "unset", "anotacoes"].includes(key));
  if (!Object.keys(entry.campos).length && !entry.unset?.length && !entry.anotacoes?.length && !extras) delete app.rascunho.tarefas[id];
}

function sizeNumber(task, withIcon = false) {
  return h("span", { class: `size-numero size-${task.size}`, title: sizeTitle(task), "aria-label": sizeTitle(task) },
    withIcon ? icon("escala") : null, String(task.size));
}

function sizeTitle(task) {
  return `Tamanho ${task.size}: ${["", "menos de uma hora com agente", "uma sessão longa ou duas curtas", "cerca de um dia ou validação fora do código",
    "vários dias, outra equipe, QA ou retrabalho", "semana ou mais; dividir"][task.size]}` + (task.size_manual ? " · marcado no quadro" : " · estimado pelo agente");
}

// Registro em Markdown simples, montado em nós (sem innerHTML): títulos, listas, parágrafos e `código`.
// Texto sempre vira nós DOM; HTML e protocolos de links não confiáveis não são executados.
function markdownInline(text, depth = 0) {
  if (depth > 4) return [text];
  const tokens = /(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\[[^\]\n]+\]\([^\s)]+\)|\*[^*\n]+\*)/g;
  return text.split(tokens).filter(Boolean).map((part) => {
    if (part.startsWith("`") && part.endsWith("`")) return h("code", {}, part.slice(1, -1));
    if (/^(\*\*[^*]+\*\*|__[^_]+__)$/.test(part)) return h("strong", {}, markdownInline(part.slice(2, -2), depth + 1));
    if (part.startsWith("*") && part.endsWith("*")) return h("em", {}, markdownInline(part.slice(1, -1), depth + 1));
    const link = part.match(/^\[([^\]]+)\]\(([^\s)]+)\)$/);
    if (link && docText) return docText.link(withDocText(null, () => markdownInline(link[1], depth + 1)), link[2]);
    if (link && /^https?:\/\//i.test(link[2])) return h("a", { href: link[2], target: "_blank", rel: "noopener noreferrer" }, link[1]);
    return docText ? docText.cards(part) : part;
  });
}

function markdown(text, depth = 0) {
  const nodes = [], lines = (text || "").replace(/\r\n?/g, "\n").split("\n");
  let i = 0, para = [], lists = [];
  const flush = () => { if (para.length) { nodes.push(h("p", {}, markdownInline(para.join(" ")))); para = []; } };
  const cells = (line) => line.trim().replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/).map((cell) => cell.trim().replace(/\\\|/g, "|"));
  const separator = (line) => line && line.includes("|") && cells(line).every((cell) => /^:?-{3,}:?$/.test(cell));
  // Front matter é informação de origem, recolhida sem descartar campos ou linhas.
  if (lines[0]?.trim() === "---") {
    const end = lines.findIndex((line, index) => index > 0 && /^(---|\.\.\.)\s*$/.test(line));
    if (end > 0) {
      const fields = [];
      for (const line of lines.slice(1, end)) {
        const field = line.match(/^([\w-]+):\s*(.*)$/);
        if (field) fields.push({ name: field[1], value: field[2] });
        else if (fields.length) fields[fields.length - 1].value += "\n" + line;
        else fields.push({ name: "Metadados", value: line });
      }
      nodes.push(h("details", { class: "documento-metadados" }, h("summary", {}, icon("campos"), "Metadados do arquivo"),
        h("dl", {}, fields.map((field) => [h("dt", {}, field.name), h("dd", {}, field.value)]))));
      i = end + 1;
    }
  }
  for (; i < lines.length; i++) {
    const line = lines[i].trimEnd();
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    const item = line.match(/^(\s*)([-*+] |\d+[.)] )(.*)$/);
    const fence = line.match(/^\s*(`{3,}|~{3,})(.*)$/);
    if (fence) {
      flush(); lists = [];
      const code = [], marker = fence[1][0], length = fence[1].length;
      while (++i < lines.length) {
        if (new RegExp("^\\s*" + marker + "{" + length + ",}\\s*$").test(lines[i])) break;
        code.push(lines[i]);
      }
      nodes.push(h("pre", { class: "documento-codigo", tabindex: "0", role: "region", "aria-label": "Trecho de código" }, h("code", {}, code.join("\n"))));
    } else if (line.includes("|") && separator(lines[i + 1])) {
      flush(); lists = [];
      const headers = cells(line), align = cells(lines[++i]), rows = [];
      while (i + 1 < lines.length && lines[i + 1].trim() && lines[i + 1].includes("|")) rows.push(cells(lines[++i]));
      const attrs = (index) => ({ style: "text-align:" + (align[index]?.endsWith(":") ? align[index].startsWith(":") ? "center" : "right" : "left") });
      nodes.push(h("div", { class: "tabela-rolagem documento-tabela", role: "region", tabindex: "0", "aria-label": "Tabela: " + headers.join(", ") },
        h("table", {}, h("thead", {}, h("tr", {}, headers.map((title, index) => h("th", { ...attrs(index), scope: "col" }, markdownInline(title))))),
          h("tbody", {}, rows.map((row) => h("tr", {}, headers.map((_, index) => h("td", attrs(index), markdownInline(row[index] || "")))))))));
    } else if (heading) {
      flush(); lists = [];
      nodes.push(h("h" + Math.min(heading[1].length + 2, 6), {}, markdownInline(heading[2])));
    } else if (/^\s*(---+|\*\*\*+|___+)\s*$/.test(line)) {
      flush(); lists = []; nodes.push(h("hr", {}));
    } else if (/^\s*>/.test(line)) {
      flush(); lists = [];
      const quote = [line.replace(/^\s*>\s?/, "")];
      while (i + 1 < lines.length && /^\s*>/.test(lines[i + 1])) quote.push(lines[++i].replace(/^\s*>\s?/, ""));
      nodes.push(h("blockquote", {}, depth < 4 ? markdown(quote.join("\n"), depth + 1) : h("p", {}, quote.join("\n"))));
    } else if (item) {
      flush();
      const indent = item[1].replace(/\t/g, "    ").length, tag = /^\d/.test(item[2]) ? "ol" : "ul";
      while (lists.length && (lists.at(-1).indent > indent || (lists.at(-1).indent === indent && lists.at(-1).tag !== tag))) lists.pop();
      if (!lists.length || lists.at(-1).indent < indent) {
        const list = h(tag, tag === "ol" ? { start: parseInt(item[2], 10) } : {});
        if (lists.length) lists.at(-1).last.append(list); else nodes.push(list);
        lists.push({ indent, tag, list, last: null });
      }
      const check = item[3].match(/^\[([ xX])\]\s+(.*)$/);
      const li = h("li", {}, check ? [h("span", { class: "documento-check", "aria-label": check[1] === " " ? "Pendente: " : "Concluído: " }, check[1] === " " ? "○" : "✓"), markdownInline(check[2])] : markdownInline(item[3]));
      lists.at(-1).list.append(li); lists.at(-1).last = li;
    } else if (!line.trim()) { flush(); lists = []; }
    else if (/^\s+/.test(line) && lists.length) lists.at(-1).last.append(" ", ...markdownInline(line.trim()));
    else { lists = []; para.push(line.trim()); }
  }
  flush();
  return nodes;
}

function taskDocument(text) {
  const match = /^## Registro\s*$/m.exec(text);
  if (!match) return markdown(text);
  const after = text.slice(match.index + match[0].length), next = /^#{1,2}\s+/m.exec(after);
  const log = next ? after.slice(0, next.index) : after;
  const entries = [], remainder = [];
  for (const line of log.split("\n")) {
    const entry = line.match(/^\s*[-*]\s+(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})\s+[—–-]\s*(.*)$/);
    if (entry) entries.push({ date: entry[1], time: entry[2], text: entry[3] });
    else if (entries.length) entries.at(-1).text += "\n" + line;
    else remainder.push(line);
  }
  if (!entries.length) return markdown(text);
  entries.sort((a, b) => (b.date + b.time).localeCompare(a.date + a.time));
  return [...markdown(text.slice(0, match.index)), h("section", { class: "registros", "aria-label": "Registro da tarefa" },
    h("div", { class: "registros-topo" }, h("h3", {}, icon("historico"), "Registro"), h("span", { class: "contador" }, entries.length)),
    h("p", { class: "registros-legenda" }, "Mais recentes primeiro"), markdown(remainder.join("\n")),
    h("ol", { class: "registros-lista" }, entries.map((entry) => h("li", { class: "registro-entrada" },
      h("header", {}, h("time", { datetime: entry.date + "T" + entry.time }, icon("calendario"), fmtDate(entry.date), h("span", {}, entry.time))),
      h("div", { class: "registro-texto" }, markdown(entry.text)))))), ...markdown(next ? after.slice(next.index) : "")];
}

function questionRecipient(task) {
  return task.destinatario || "Você";
}

function questionStatus(task) {
  return task.resposta ? "Respondida" : "Aguardando " + questionRecipient(task);
}

function stateLabel(task) {
  if (task.tipo === "pergunta") return h("span", { class: "estado-grande aberto" }, icon("pergunta"), questionStatus(task));
  if (task.papel === "concluido") return h("span", { class: "estado-grande fechado" }, icon("fechado"), "Concluída");
  if (task.papel === "arquivado") return h("span", { class: "estado-grande arquivado" }, icon("arquivado"), "Arquivada");
  return h("span", { class: "estado-grande aberto", title: "Situação da tarefa; a etapa do fluxo aparece em Status" }, icon("aberto"), "Situação: aberta");
}

function sideSection(title, ...content) {
  const body = content.flat(Infinity).filter(Boolean);
  const symbols = { "Campos": "campos", "Relacionamentos": "relacoes", "Documentos": "clipe", "Links": "corrente", "Anotações": "livro" };
  return h("section", { class: "lateral-secao" }, h("h4", {}, icon(symbols[title] || "mais"), title), body.length ? body : h("p", { class: "vazio" }, "Nenhum"));
}

function draftAnnotations(data, operations = []) {
  let seq = data.anotacoes_seq || 0;
  const notes = new Map((data.anotacoes || []).map(note => [note.numero, note]));
  for (const op of operations) {
    const number = op.acao === "criar" ? ++seq : op.numero;
    if (op.acao === "excluir") notes.delete(number);
    else notes.set(number, { numero: number, titulo: op.titulo, texto: op.texto });
  }
  return [...notes.values()];
}

async function fetchAttachment(id, item) {
  const query = new URLSearchParams({ tarefa: id, id: item.id });
  const response = await fetch("/api/anexo?" + query, { headers: { "X-YABook-Token": TOKEN } });
  if (!response.ok) throw new Error((await response.json()).error);
  return response.blob();
}

// Anexo local: o arquivo fica na base confidencial da máquina que o guardou.
function attachmentPlace(item, missing) {
  return !item.local ? null : !missing ? "só nesta máquina"
    : item.maquina ? `só na máquina ${item.maquina}` : "base confidencial de outra máquina";
}

function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = h("a", { href: url, download: name, onclick: event => event.stopPropagation() });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function downloadAttachment(id, item) {
  try {
    saveBlob(await fetchAttachment(id, item), item.nome);
  } catch (error) {
    announce("Falha ao baixar anexo: " + error.message);
  }
}

// Documento geral do anexo confidencial: texto versionado, legível nas máquinas sem o original.
// Manter em sincronia com CLASSIFICATIONS em general_docs.py.
const CLASSIFICACOES = { interna: "Interna", confidencial: "Confidencial", restrita: "Restrita" };

function generalDocument(doc, { nota, original, open = false } = {}) {
  const omitted = doc.omitidos || [];
  return h("details", { class: "material-item documento-geral", open },
    h("summary", {}, `Documento geral · ${CLASSIFICACOES[doc.classificacao] || doc.classificacao}${nota ? ` · ${nota}` : ""}`),
    original ? h("p", { class: "vazio" }, original) : null,
    h("div", { class: "material-acoes" }, h("button", { type: "button", class: "botao pequeno", onclick: () => openDocument(doc) }, "Ler em tela ampla")),
    h("div", { class: "markdown" }, markdown(doc.resumo)),
    omitted.length ? h("p", { class: "sub" }, h("strong", {}, "Só no original: "), omitted.join("; ")) : null);
}

// A cópia com tarjas abre no visualizador de anexos, que também a baixa em Markdown.
function openDocument(doc) {
  const blob = new Blob([doc.resumo], { type: "text/markdown" });
  openPreview([{ nome: (doc.nome || "Anexo confidencial").replace(/\.[^.]+$/, "") + " (documento geral).md", tamanho: blob.size,
    nota: "cópia com tarjas", load: async () => blob }], 0);
}

// Visualizador de anexos: o tipo vem da extensão; o conteúdo vira nós DOM (sem innerHTML).
const ATTACHMENT_ACCEPT = ".pdf,.docx,.xlsx,.pptx,.odt,.ods,.txt,.md,.csv,.json,.log,.png,.jpg,.jpeg,.gif,.webp";
const PREVIEW_KIND = { ".pdf": "pdf", ".png": "imagem", ".jpg": "imagem", ".jpeg": "imagem", ".gif": "imagem", ".webp": "imagem",
  ".md": "markdown", ".txt": "texto", ".log": "texto", ".json": "json", ".csv": "csv" };
const PREVIEW_MIME = { ".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
  ".gif": "image/gif", ".webp": "image/webp" };
const PREVIEW_ROWS = 500;

function attachmentExt(name) {
  return (String(name || "").match(/\.[^./\\]+$/)?.[0] || "").toLowerCase();
}

function previewKind(name) {
  return PREVIEW_KIND[attachmentExt(name)] || null;
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes)) return "";
  const text = bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${(bytes / 1024).toFixed(bytes < 10240 ? 1 : 0)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;
  return text.replace(".", ",");
}

// UTF-8 primeiro; arquivos antigos (Latin-1/Windows-1252) caem no recuo sem caracteres trocados por "�".
function decodeText(buffer) {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(buffer).replace(/^﻿/, "");
  } catch {
    return new TextDecoder("windows-1252").decode(buffer);
  }
}

// CSV com aspas, quebra de linha dentro de campo e separador detectado na primeira linha (; , ou tab).
function parseCsv(text) {
  const first = text.split(/\r?\n/, 1)[0] || "";
  const delimiter = [";", ",", "\t"].reduce((best, d) => first.split(d).length > first.split(best).length ? d : best, ";");
  const rows = [];
  let row = [], cell = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; }
      else if (ch === '"') quoted = false;
      else cell += ch;
    } else if (ch === '"' && !cell) quoted = true;
    else if (ch === delimiter) { row.push(cell); cell = ""; }
    else if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && text[i + 1] === "\n") i++;
      row.push(cell); rows.push(row); row = []; cell = "";
    } else cell += ch;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return { delimiter, rows };
}

function csvTable(text) {
  const { rows } = parseCsv(text);
  if (!rows.length) return h("p", { class: "vazio" }, "Arquivo vazio.");
  const [head, ...body] = rows;
  const shown = body.slice(0, PREVIEW_ROWS);
  return [h("div", { class: "tabela-rolagem visualizador-tabela", role: "region", tabindex: "0", "aria-label": "Tabela do CSV" },
    h("table", {}, h("thead", {}, h("tr", {}, head.map(cell => h("th", {}, cell)))),
      h("tbody", {}, shown.map(cells => h("tr", {}, cells.map(cell => h("td", {}, cell))))))),
    body.length > shown.length ? h("p", { class: "vazio" }, `Mostrando ${shown.length} de ${body.length} linhas; baixe para ver tudo.`) : null];
}

// Conteúdo do visualizador para um tipo; `url` só é usado por PDF e imagem.
function previewContent(kind, buffer, url, name) {
  if (kind === "pdf") return h("iframe", { class: "visualizador-pdf", src: url, title: name });
  if (kind === "imagem") {
    const image = h("img", { class: "visualizador-imagem", src: url, alt: name, title: "Clique para alternar entre ajustar à tela e tamanho real" });
    image.addEventListener("click", () => image.classList.toggle("real"));
    return h("div", { class: "visualizador-imagem-area" }, image);
  }
  const text = decodeText(buffer);
  if (kind === "csv") return csvTable(text);
  if (kind === "json") {
    let pretty = text;
    try { pretty = JSON.stringify(JSON.parse(text), null, 2); } catch { /* JSON inválido: mostra o texto original. */ }
    return h("pre", { class: "visualizador-texto", tabindex: "0" }, pretty);
  }
  if (kind === "markdown") {
    const rendered = h("div", { class: "markdown visualizador-markdown" }, markdown(text));
    const raw = h("pre", { class: "visualizador-texto", tabindex: "0", hidden: true }, text);
    const toggle = h("button", { type: "button", class: "botao pequeno visualizador-alternar" }, "Ver texto original");
    toggle.addEventListener("click", () => {
      raw.hidden = !raw.hidden;
      rendered.hidden = !raw.hidden;
      toggle.textContent = raw.hidden ? "Ver texto original" : "Ver formatado";
    });
    return [toggle, rendered, raw];
  }
  return h("pre", { class: "visualizador-texto", tabindex: "0" }, text);
}

// Rola até o título `position` do Markdown aberto: é a parte da página ligada ao card.
function showHeading(body, position) {
  const heading = body.querySelectorAll(".visualizador-markdown > :is(h3, h4, h5, h6)")[position];
  heading?.classList.add("parte-ligada");
  heading?.scrollIntoView({ block: "start" });
}

// entries: [{ nome, tamanho, nota, posicao, load: () => Promise<Blob> }]; abre em `index`.
function openPreview(entries, index) {
  closePreview();
  const body = h("div", { class: "visualizador-corpo" });
  const title = h("h2", {}), info = h("span", { class: "visualizador-info" });
  const prev = h("button", { type: "button", class: "botao pequeno", title: "Anterior (←)", "aria-label": "Arquivo anterior" }, "‹");
  const next = h("button", { type: "button", class: "botao pequeno", title: "Próximo (→)", "aria-label": "Próximo arquivo" }, "›");
  const download = h("button", { type: "button", class: "botao pequeno" }, "Baixar");
  const close = h("button", { type: "button", class: "botao pequeno", "aria-label": "Fechar visualizador", title: "Fechar (Esc)" }, icon("fechar"));
  const dialog = h("dialog", { class: "visualizador", "aria-label": "Visualizar arquivo" },
    h("header", { class: "visualizador-topo" }, h("div", { class: "visualizador-titulo" }, title, info),
      h("div", { class: "visualizador-acoes" }, entries.length > 1 ? [prev, next] : null, download, close)),
    body);
  const state = { dialog, index, generation: 0, url: null, blob: null };
  app.visualizador = state;
  const release = () => { if (state.url) URL.revokeObjectURL(state.url); state.url = null; state.blob = null; };
  const show = async (position) => {
    state.index = (position + entries.length) % entries.length;
    const entry = entries[state.index], generation = ++state.generation, kind = previewKind(entry.nome);
    release();
    title.textContent = entry.nome;
    info.textContent = [entries.length > 1 ? `${state.index + 1} de ${entries.length}` : null, formatBytes(entry.tamanho), entry.nota]
      .filter(Boolean).join(" · ");
    fill(body, h("p", { class: "vazio" }, "Carregando…"));
    try {
      const blob = await entry.load();
      if (generation !== state.generation) return;
      const mime = PREVIEW_MIME[attachmentExt(entry.nome)];
      state.blob = blob;
      state.url = mime ? URL.createObjectURL(new Blob([blob], { type: mime })) : null;
      fill(body, kind ? previewContent(kind, kind === "pdf" || kind === "imagem" ? null : await blob.arrayBuffer(), state.url, entry.nome)
        : h("div", { class: "visualizador-vazio" }, h("p", {}, "Este formato não tem visualização no navegador."),
          h("button", { type: "button", class: "botao pequeno", onclick: () => saveBlob(blob, entry.nome) }, "Baixar arquivo")));
      if (entry.posicao != null) showHeading(body, entry.posicao);
    } catch (error) {
      if (generation === state.generation) fill(body, h("p", { class: "aviso erro" }, "Não foi possível abrir o arquivo: " + error.message));
    }
  };
  prev.addEventListener("click", () => show(state.index - 1));
  next.addEventListener("click", () => show(state.index + 1));
  close.addEventListener("click", () => dialog.close());
  download.addEventListener("click", async () => {
    const entry = entries[state.index];
    try { saveBlob(state.blob || await entry.load(), entry.nome); } catch (error) { announce("Falha ao baixar o arquivo: " + error.message); }
  });
  dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("keydown", event => {
    if (entries.length < 2 || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.target instanceof Element && event.target.closest("input, textarea, select")) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") { event.preventDefault(); show(state.index + (event.key === "ArrowLeft" ? -1 : 1)); }
  });
  dialog.addEventListener("close", () => {
    state.generation++;
    release();
    dialog.remove();
    if (app.visualizador === state) app.visualizador = null;
  });
  document.body.append(dialog);
  dialog.showModal();
  show(index);
}

function closePreview() {
  if (app.visualizador?.dialog.open) app.visualizador.dialog.close();
}

function taskLinkUrl(value) {
  if (typeof value !== "string" || !/^https?:\/\/[^/?#]/i.test(value) || /[\s\\]/.test(value)) return null;
  try {
    const url = new URL(value);
    return url.username || url.password || url.port === "0" ? null : url;
  } catch {
    return null;
  }
}

function taskLinks(detail, editable) {
  const id = detail.data.id;
  let links = (editable ? app.rascunho.tarefas[id]?.campos.links : null) ?? detail.data.links ?? [];
  const list = h("div", { class: "material-lista" });
  const linkAddress = entry => typeof entry === "string" ? entry : entry?.url;
  const namedLink = (url, nome) => nome ? { url, nome } : url;
  const nameField = (input) => h("label", { class: "campo" }, h("span", {}, "Nome do link (opcional)"), input);
  const showLinks = () => fill(list, links.length
    ? links.map((entry, index) => {
      const address = linkAddress(entry);
      const url = taskLinkUrl(address);
      const label = entry?.nome || address;
      return h("div", { class: "material-link" },
        h("div", { class: "material-arquivo" },
          url ? h("a", { href: url.href, title: address, target: "_blank", rel: "noopener noreferrer" }, label) : h("span", {}, label),
          editable ? h("button", { type: "button", class: "botao pequeno", "aria-label": "Remover link " + label,
            onclick: () => stageLinks(links.filter((_, position) => position !== index)) }, "Remover") : null),
        editable && url ? nameForm(address, entry?.nome, index) : null);
    })
    : h("p", { class: "vazio" }, "Nenhum link."));
  function stageLinks(next) {
    if (!app.editando || app.salvando) return;
    draftTask(id, { links: next }, {}, detail.base);
    links = next;
    showLinks();
    renderToolbar();
    announce("Links atualizados no rascunho.");
  }
  function nameForm(address, currentName, index) {
    const name = h("input", { value: currentName || "", maxlength: 160 });
    const form = h("form", { class: "material-form", onsubmit: event => {
      event.preventDefault();
      stageLinks(links.map((link, position) => position === index ? namedLink(address, name.value.trim()) : link));
    } }, nameField(name), h("button", { type: "submit", class: "botao pequeno" }, "Aplicar nome ao rascunho"));
    return h("details", { class: "material-item" }, h("summary", {}, "Editar nome"), form);
  }
  function linkForm() {
    const address = h("input", { type: "url", required: true, placeholder: "https://", autocomplete: "off" });
    const name = h("input", { maxlength: 160 });
    const error = h("p", { class: "vazio", role: "status", hidden: true });
    const form = h("form", { class: "material-form", onsubmit: event => {
      event.preventDefault();
      if (!app.editando || app.salvando) return;
      const url = taskLinkUrl(address.value.trim());
      const message = !url ? "Informe um endereço HTTP ou HTTPS válido, sem credenciais na URL."
        : links.some(link => taskLinkUrl(linkAddress(link))?.href === url.href) ? "Este link já está na tarefa." : "";
      error.textContent = message;
      error.hidden = !message;
      if (message) return;
      stageLinks([...links, namedLink(url.href, name.value.trim())]);
      address.value = "";
      name.value = "";
      address.focus();
    } }, h("label", { class: "campo" }, h("span", {}, "Endereço do link"), address), nameField(name), error,
    h("button", { type: "submit", class: "botao pequeno" }, "Adicionar ao rascunho"));
    return h("details", { class: "material-item material-form" }, h("summary", {}, "Adicionar link"), form);
  }
  showLinks();
  return sideSection("Links", list, editable ? linkForm() : null);
}

async function cardDocuments(body) {
  const response = await sendWrite("/api/documentos", { method: "POST",
    headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN }, body: JSON.stringify(body) });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Não foi possível falar com o Docs.");
  return result;
}

async function fetchDocument(id, page) {
  const response = await fetch("/api/documento?" + new URLSearchParams({ tarefa: id, pagina: page }), { headers: { "X-YABook-Token": TOKEN } });
  if (!response.ok) throw new Error((await response.json()).error);
  return response.blob();
}

// Documentos do Docs ligados ao card (#967). Guardar vale na hora, sem passar pelo rascunho.
function docsPages(detail, editable) {
  const id = detail.data.id, docs = detail.docs || {}, items = docs.documentos || [];
  const status = h("p", { class: "vazio", role: "status" }, app.docsAviso?.id === id ? app.docsAviso.texto : docs.aviso || "");
  app.docsAviso = null;
  const run = async (button, body, waiting) => {
    button.disabled = true;
    status.textContent = waiting;
    try {
      const result = await cardDocuments({ tarefa: id, ...body });
      if (result.confirmar) return result;
      app.docsAviso = { id, texto: result.aviso || "" };
      // Quem já abriu outro card não é trazido de volta.
      if (status.isConnected) await openTask(id, null, { recarga: true });
      announce(result.aviso || "Docs atualizado.");
      return result;
    } catch (error) {
      status.textContent = error.message;
      if (!status.isConnected) announce(error.message);
    } finally { button.disabled = false; }
  };
  const viewable = items.filter(item => item.disponivel && previewKind(item.nome)).map(item => ({ item, nome: item.nome, tamanho: item.tamanho,
    nota: [item.titulo_secao ? "Parte: " + item.titulo_secao : null, item.pagina].filter(Boolean).join(" · "), posicao: item.posicao,
    load: () => fetchDocument(id, item.pagina) }));
  const row = item => {
    const index = viewable.findIndex(entry => entry.item === item);
    const action = (text, acao, waiting) => h("button", { type: "button", class: "botao pequeno",
      onclick: event => run(event.currentTarget, { acao, pagina: item.pagina }, waiting) }, text);
    return h("div", { class: "material-anexo" },
      h("div", { class: "material-arquivo" },
        h("span", { title: item.pagina }, item.nome, item.titulo_secao || item.secao ? h("small", { class: "sub" }, "Parte: " + (item.titulo_secao || item.secao)) : null),
        index < 0 ? null : h("button", { type: "button", class: "botao pequeno", onclick: () => openPreview(viewable, index) }, "Visualizar"),
        item.disponivel ? h("button", { type: "button", class: "botao pequeno", onclick: async () => {
          try { saveBlob(await fetchDocument(id, item.pagina), item.nome); } catch (error) { announce("Falha ao baixar o arquivo: " + error.message); }
        } }, "Baixar") : null,
        item.disponivel && !item.enviado ? action("Enviar", "enviar", "Enviando ao Docs…") : null,
        !item.disponivel && docs.ligado ? action("Atualizar o Docs", "receber", "Atualizando o Docs…") : null),
      item.disponivel && !item.enviado ? h("p", { class: "vazio" }, "Só nesta máquina: falta enviar ao Docs.") : null,
      !item.disponivel ? h("p", { class: "vazio" }, docs.ligado ? "Ainda não está no Docs desta máquina." : "O Docs não está nesta máquina.")
        : item.aviso ? h("p", { class: "vazio" }, "Aviso: " + item.aviso + ".") : null);
  };
  const form = () => {
    const file = h("input", { type: "file", required: true, accept: ATTACHMENT_ACCEPT });
    const folder = h("select", { required: true }, h("option", { value: "" }, "Escolha a pasta"),
      docs.pastas.map(name => h("option", { value: name, selected: name === docs.pasta }, name)));
    const confirm = h("div", {}), submit = h("button", { type: "submit", class: "botao pequeno" }, "Guardar no Docs");
    let blob = null;
    const send = async (button, conferido) => {
      const selected = file.files[0];
      confirm.replaceChildren();
      if (!selected) return;
      if (!selected.size || selected.size > 1000000) { status.textContent = "Cada arquivo deve ter entre 1 byte e 1 MB."; return; }
      blob = selected;
      const base64 = await fileBase64(selected);
      const result = await run(button, { acao: "adicionar", nome: selected.name, base64, pasta: folder.value, conferido }, "Guardando no Docs…");
      if (!result?.confirmar || blob !== selected) return;
      status.textContent = result.confirmar;
      confirm.replaceChildren(h("button", { type: "button", class: "botao pequeno", onclick: event => send(event.currentTarget, true) }, "Guardar assim mesmo"));
    };
    file.addEventListener("change", () => { blob = null; confirm.replaceChildren(); status.textContent = ""; });
    return h("details", { class: "material-item" }, h("summary", {}, "Adicionar arquivo"),
      h("form", { class: "material-form", onsubmit: event => { event.preventDefault(); send(submit, false); } },
        h("label", { class: "campo" }, h("span", {}, "Arquivo, até 1 MB"), file),
        h("label", { class: "campo" }, h("span", {}, docs.pasta ? "Pasta no Docs" : "Este card não tem assunto com pasta no Docs. Onde guardar?"), folder),
        submit, confirm));
  };
  const empty = docs.ligado && !items.length && !(detail.data.anexos || []).length;
  return h("div", { class: "material-lista" }, items.map(row), empty ? h("p", { class: "vazio" }, "Nenhum documento.") : null, docs.ligado && !editable ? form() : null, status);
}

function taskMaterials(detail, editable) {
  const data = detail.data, id = data.id;
  const notesPanel = h("div", { class: "material-lista" });
  const filesPanel = h("div", { class: "material-lista" });
  const pending = () => app.anexosRascunho[id];
  const label = (field, text) => h("label", { class: "campo" }, h("span", {}, text), field);

  function stageNote(op) {
    if (!app.editando || app.salvando) return;
    const entry = app.rascunho.tarefas[id];
    draftTask(id, {}, {
      anotacoes: [...(entry?.anotacoes || []), op],
    }, detail.base);
    renderNotes();
    renderToolbar();
    announce("Anotação atualizada no rascunho.");
  }

  function noteForm(note) {
    const title = h("input", { value: note?.titulo || "", required: true, maxlength: 160 });
    const text = h("textarea", { rows: 4, required: true, maxlength: 20000 }, note?.texto || "");
    return h("form", { class: "material-form", onsubmit: event => {
      event.preventDefault();
      if (!title.value.trim() || !text.value.trim()) {
        announce("Preencha o título e o conteúdo da anotação.");
        return;
      }
      stageNote({ acao: note ? "editar" : "criar", numero: note?.numero, titulo: title.value.trim(), texto: text.value.trim() });
    } }, label(title, "Título da anotação"), label(text, "Conteúdo em Markdown"),
    h("button", { type: "submit", class: "botao pequeno" }, "Aplicar anotação ao rascunho"));
  }

  function renderNotes() {
    const notes = draftAnnotations(data, editable ? app.rascunho.tarefas[id]?.anotacoes : []);
    fill(notesPanel,
      notes.length ? notes.map(note => h("details", { class: "material-item" },
        h("summary", {}, "Nota " + String(note.numero).padStart(2, "0") + " · " + note.titulo),
        h("div", { class: "markdown" }, markdown(note.texto)),
        editable ? h("div", { class: "material-acoes" },
          h("details", {}, h("summary", {}, "Editar anotação"), noteForm(note)),
          h("button", { type: "button", class: "botao pequeno", onclick: () => stageNote({ acao: "excluir", numero: note.numero }) }, "Excluir anotação")) : null))
        : h("p", { class: "vazio" }, "Nenhuma anotação."),
      editable ? h("details", { class: "material-item" }, h("summary", {}, "Nova anotação"), noteForm()) : null);
  }

  function fileForm() {
    const file = h("input", { type: "file", required: true, accept: ATTACHMENT_ACCEPT });
    const name = h("input", { maxlength: 145 });
    const storage = h("select", { required: true }, h("option", { value: "" }, "Escolha onde guardar"),
      h("option", { value: "local", disabled: !app.estado.base_confidencial }, "Base confidencial local"),
      detail.docs?.ligado ? null : h("option", { value: "compartilhado" }, "Repositório privado de tarefas"));
    const error = h("p", { class: "vazio", role: "status" });
    return h("form", { class: "material-form", onsubmit: event => {
      event.preventDefault();
      const selected = file.files[0];
      if (!app.editando || app.salvando || !selected) return;
      if (!selected.size || selected.size > 1000000) {
        error.textContent = "Cada anexo deve ter entre 1 byte e 1 MB.";
        return;
      }
      const ext = selected.name.match(/\.[^.]+$/)?.[0] || "";
      const local = storage.value === "local";
      const nome = name.value.trim() ? name.value.trim() + ext
        : local ? "Documento confidencial" + ext : selected.name;
      const entry = pendingEntry();
      if (draftBytes() + selected.size > 1300000) {
        error.textContent = "Salve os anexos atuais antes de incluir mais arquivos.";
        return;
      }
      entry.items.push({ nome, local, file: selected });
      app.anexosRascunho[id] = entry;
      renderFiles();
      renderToolbar();
      announce("Anexo incluído no rascunho.");
    } }, label(file, "Arquivo"), label(name, "Nome genérico no card (opcional)"), label(storage, "Armazenamento"), error,
    h("button", { type: "submit", class: "botao pequeno" }, "Adicionar ao rascunho"));
  }

  // Rascunho de anexos da tarefa: `items` são envios novos; `edits[chave]` guarda nome, arquivo/texto novo ou exclusão.
  function pendingEntry() {
    const entry = pending() || { revision: detail.revision, items: [], edits: {} };
    entry.edits ??= {};
    return entry;
  }

  function commitEntry(entry, message) {
    if (entry.items.length || Object.keys(entry.edits).length) app.anexosRascunho[id] = entry;
    else delete app.anexosRascunho[id];
    renderFiles();
    renderToolbar();
    if (message) announce(message);
  }

  function editForm(item, edit) {
    const ext = attachmentExt(item.nome);
    const kind = previewKind(item.nome);
    const textual = ["markdown", "texto", "json", "csv"].includes(kind);
    const name = h("input", { maxlength: 160, value: edit.nome || item.nome, required: true });
    const file = h("input", { type: "file", accept: ext });
    const text = textual ? h("textarea", { rows: 12, class: "material-texto", spellcheck: "false", placeholder: "Carregando o conteúdo…", disabled: true }) : null;
    const error = h("p", { class: "vazio", role: "status" });
    // Base de comparação: o texto do rascunho, se já houver, ou o salvo.
    let baseline = null;
    const loadText = async () => {
      if (!text || baseline !== null) return;
      try {
        baseline = decodeText(await (edit.file || await fetchAttachment(id, item)).arrayBuffer());
        text.value = baseline;
        baseline = text.value; // o campo troca \r\n por \n; comparar com o original marcaria edição sem ter havido
        text.disabled = false;
        text.placeholder = "";
      } catch (err) {
        text.placeholder = "Não foi possível carregar o texto: " + err.message;
      }
    };
    const form = h("form", { class: "material-form", onsubmit: event => {
      event.preventDefault();
      if (!app.editando || app.salvando) return;
      const entry = pendingEntry();
      const next = { ...entry.edits[item.id] };
      const newName = name.value.trim();
      if (attachmentExt(newName) !== ext) { error.textContent = `Mantenha a extensão ${ext} no nome.`; return; }
      const chosen = file.files[0];
      const textChanged = !!text && !text.disabled && text.value !== baseline;
      if (chosen && textChanged) { error.textContent = "Escolha um arquivo novo ou edite o texto, não os dois."; return; }
      const replacement = chosen || (textChanged ? new Blob([text.value], { type: "text/plain;charset=utf-8" }) : null);
      if (replacement && (!replacement.size || replacement.size > 1000000)) { error.textContent = "O anexo deve ter entre 1 byte e 1 MB."; return; }
      if (replacement && draftBytes() - (next.file?.size || 0) + replacement.size > 1300000) {
        error.textContent = "Salve os anexos atuais antes de incluir mais arquivos."; return;
      }
      if (newName !== item.nome) next.nome = newName; else delete next.nome;
      if (replacement) next.file = replacement;
      if (!next.nome && !next.file) { error.textContent = "Nada mudou neste anexo."; return; }
      entry.edits[item.id] = next;
      commitEntry(entry, "Edição do anexo incluída no rascunho.");
    } }, label(name, "Nome no card"), label(file, "Substituir arquivo (" + ext + ")"),
      text ? label(text, "Conteúdo") : null, error,
      h("div", { class: "material-acoes" },
        h("button", { type: "submit", class: "botao pequeno" }, "Aplicar no rascunho"),
        h("button", { type: "button", class: "botao pequeno perigo", onclick: () => {
          if (!app.editando || app.salvando) return;
          const entry = pendingEntry();
          entry.edits[item.id] = { excluir: true };
          commitEntry(entry, "Exclusão do anexo incluída no rascunho.");
        } }, "Excluir anexo")));
    const box = h("details", { class: "material-item" }, h("summary", {}, "Editar"), form);
    box.addEventListener("toggle", () => { if (box.open) loadText(); });
    return box;
  }

  // `doc` é o documento atual (ou do rascunho); `apply` recebe o texto novo ou null para retirar.
  function documentForm(doc, apply) {
    const classification = h("select", { required: true }, Object.entries(CLASSIFICACOES).map(([value, text]) =>
      h("option", { value, selected: (doc?.classificacao || "confidencial") === value }, text)));
    const summary = h("textarea", { rows: 14, required: true, maxlength: 20000,
      placeholder: "Cópia do anexo, com tarjas como [cliente] ou [valor] no que é crítico" }, doc?.resumo || "");
    const omitted = h("textarea", { rows: 3, placeholder: "Uma categoria por linha, como: regras de negócio internas" },
      (doc?.omitidos || []).join("\n"));
    const error = h("p", { class: "vazio", role: "status" });
    return h("details", { class: "material-item" }, h("summary", {}, doc ? "Editar documento geral" : "Criar documento geral"),
      h("form", { class: "material-form", onsubmit: event => {
        event.preventDefault();
        if (!app.editando || app.salvando) return;
        if (!summary.value.trim()) { error.textContent = "Escreva o texto."; return; }
        apply({ classificacao: classification.value, resumo: summary.value.trim(),
          omitidos: omitted.value.split("\n").map(line => line.trim()).filter(Boolean) });
      } },
      h("p", { class: "vazio" }, "Este texto e o nome do anexo aparecem em todas as máquinas. Copie o conteúdo e troque o que é crítico por tarjas, como [cliente], [pessoa], [valor] ou [caminho]."),
      label(classification, "Classificação"), label(summary, "Cópia com tarjas, em Markdown"),
      label(omitted, "Informações tarjadas, uma por linha"), error,
      h("div", { class: "material-acoes" },
        h("button", { type: "submit", class: "botao pequeno" }, "Revisar no rascunho"),
        doc ? h("button", { type: "button", class: "botao pequeno perigo", onclick: () => {
          if (app.editando && !app.salvando) apply(null);
        } }, "Retirar documento geral") : null)));
  }

  function renderFiles() {
    const files = data.anexos || [];
    const documents = detail.documentos_gerais || [];
    const entry = editable ? pending() : null;
    const staged = entry?.items || [];
    const edits = entry?.edits || {};
    const shownName = item => edits[item.id]?.nome || item.nome;
    const missing = new Set(detail.anexos_indisponiveis || []);
    const place = item => attachmentPlace(item, missing.has(item.id));
    // Navegação do visualizador: anexos salvos (com a edição do rascunho) e novos que o navegador consegue exibir.
    const viewable = [
      ...files.filter(item => !edits[item.id]?.excluir && !missing.has(item.id)).map(item => {
        const edit = edits[item.id];
        return { item, nome: shownName(item), tamanho: edit?.file?.size ?? item.tamanho,
          nota: edit ? "editado no rascunho" : place(item),
          load: () => edit?.file ? Promise.resolve(edit.file) : fetchAttachment(id, item) };
      }),
      ...staged.map(item => ({ item, nome: item.nome, tamanho: item.file.size, nota: "no rascunho", load: async () => item.file })),
    ].filter(entry => previewKind(entry.nome));
    const viewButton = item => {
      const index = viewable.findIndex(entry => entry.item === item);
      return index < 0 ? null : h("button", { type: "button", class: "botao pequeno", onclick: () => openPreview(viewable, index) }, "Visualizar");
    };
    const undo = item => h("button", { type: "button", class: "botao pequeno", onclick: () => {
      if (!app.editando || app.salvando) return;
      const current = pendingEntry();
      delete current.edits[item.id];
      commitEntry(current, "Edição do anexo desfeita.");
    } }, "Desfazer");
    const savedRow = item => {
      const edit = edits[item.id];
      if (edit?.excluir) {
        return h("div", { class: "material-arquivo material-excluido" },
          h("span", {}, item.nome + " · será excluído ao salvar"), undo(item));
      }
      const saved = documents.find(doc => doc.anexo === item.id);
      const drafted = !!edit && "documento" in edit;
      const doc = drafted ? edit.documento : saved;
      const marks = [edit?.nome ? "renomeado" : null, edit?.file ? "conteúdo novo" : null,
        drafted && !doc ? "documento geral retirado" : null].filter(Boolean);
      const changed = Date.parse(item.alterado_em);
      return h("div", { class: "material-anexo" },
        Number.isFinite(changed) ? h("time", { class: "sub", datetime: item.alterado_em },
          "Última alteração: " + CHANGE_FULL.format(changed)) : null,
        h("div", { class: "material-arquivo" },
          h("span", {}, shownName(item), item.local ? " · " + place(item) : "", marks.length ? ` · ${marks.join(" e ")} no rascunho` : ""),
          viewButton(item),
          h("button", { type: "button", class: "botao pequeno", disabled: missing.has(item.id),
            title: missing.has(item.id) ? "Arquivo indisponível nesta máquina" : null,
            onclick: () => downloadAttachment(id, item) }, "Baixar"),
          edit ? undo(item) : null),
        !item.local ? null : doc ? generalDocument(doc, { nota: drafted ? "revise antes de salvar" : null, open: drafted,
          original: missing.has(item.id) ? "O original não está nesta máquina." : null })
          : h("p", { class: "vazio" }, "Sem documento geral: nas outras máquinas só aparece o nome do anexo."),
        editable && item.local ? documentForm(doc, value => {
          const entry = pendingEntry();
          const next = { ...entry.edits[item.id] };
          if (value || saved) next.documento = value; else delete next.documento;
          if (Object.keys(next).length) entry.edits[item.id] = next; else delete entry.edits[item.id];
          commitEntry(entry, value ? "Documento geral no rascunho. Revise o texto antes de salvar." : "Documento geral retirado no rascunho.");
        }) : null,
        editable ? editForm(item, edit || {}) : null);
    };
    fill(filesPanel,
      files.map(savedRow),
      staged.map((item, index) => h("div", { class: "material-anexo" }, h("div", { class: "material-arquivo" },
        h("span", {}, item.nome + " · no rascunho"),
        viewButton(item),
        h("button", { type: "button", class: "botao pequeno", onclick: () => {
          if (!app.editando || app.salvando) return;
          const current = pendingEntry();
          current.items.splice(index, 1);
          commitEntry(current);
        } }, "Remover do rascunho")),
        item.documento ? generalDocument(item.documento, { nota: "revise antes de salvar", open: true }) : null,
        item.local && editable ? documentForm(item.documento, value => {
          if (value) item.documento = value; else delete item.documento;
          commitEntry(pendingEntry(), value ? "Documento geral no rascunho. Revise o texto antes de salvar." : "Documento geral retirado no rascunho.");
        }) : null)),
      documents.filter(doc => doc.original === "sem_vinculo").map(doc => generalDocument(doc, { nota: "sem anexo",
        original: `O anexo deste documento foi trocado por uma versão antiga do plugin. Peça ao agente para vincular ${doc.id}.` })),
      !files.length && !staged.length && !detail.docs?.ligado && !detail.docs?.documentos?.length ? h("p", { class: "vazio" }, "Nenhum documento.") : null,
      editable ? h("details", { class: "material-item" }, h("summary", {}, detail.docs?.ligado ? "Anexar confidencial" : "Anexar arquivo"),
        h("p", { class: "vazio" }, detail.docs?.ligado
          ? "Até 1 MB. Fica só nesta máquina. Para guardar no Docs, saia da edição e use Adicionar arquivo."
          : "Até 1 MB por arquivo. Use a base local para material interno. Salve antes de recarregar."),
        fileForm()) : null);
  }
  renderNotes();
  renderFiles();
  const attached = (data.anexos || []).length && detail.docs?.ligado;
  return [sideSection("Documentos", docsPages(detail, editable), attached ? h("p", { class: "vazio" }, "Anexos guardados no card") : null, filesPanel), taskLinks(detail, editable), sideSection("Anotações", notesPanel)];
}

// Bytes pendentes no rascunho de anexos (envios novos e substituições), limitados por salvamento.
function draftBytes() {
  return Object.values(app.anexosRascunho).reduce((sum, entry) => sum
    + entry.items.reduce((total, item) => total + item.file.size, 0)
    + Object.values(entry.edits || {}).reduce((total, edit) => total + (edit.file?.size || 0), 0), 0);
}

function fileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

async function draftChanges(draft, files) {
  const ids = new Set([...Object.keys(draft.tarefas), ...Object.keys(files)]);
  return Promise.all([...ids].map(async id => {
    const entry = draft.tarefas[id] || {};
    const pending = files[id];
    // Envie a revisão de cada edição. Mesmo um anexo isolado pode ficar desatualizado.
    const revisions = [entry.revision, pending?.revision].filter(Boolean);
    const revision = new Set(revisions).size === 1 ? revisions[0] : null;
    // Edições e exclusões primeiro (por chave do anexo salvo), depois os envios novos.
    const edits = await Promise.all(Object.entries(pending?.edits || {}).map(async ([key, edit]) => edit.excluir
      ? { acao: "excluir", id: key }
      : { acao: "editar", id: key, ...(edit.nome ? { nome: edit.nome } : {}), ...(edit.file ? { base64: await fileBase64(edit.file) } : {}),
        ...("documento" in edit ? { documento: edit.documento } : {}) }));
    const anexos = edits.concat(await Promise.all((pending?.items || []).map(async x =>
      ({ nome: x.nome, local: x.local, base64: await fileBase64(x.file), ...(x.documento ? { documento: x.documento } : {}) }))));
    return { id, revision, campos: entry.campos, unset: entry.unset || [], registro: entry.registro, arquivar: entry.arquivar,
      anotacoes: entry.anotacoes || [], anexos };
  }));
}

function taskTextSection(id, title, iconName, text, empty) {
  const heading = id + "-titulo";
  return h("section", { class: "tarefa-texto " + id, "aria-labelledby": heading },
    h("h3", { id: heading }, icon(iconName), title),
    text?.trim() ? h("div", { class: "markdown" }, markdown(text)) : h("p", { class: "vazio" }, empty));
}

function taskMemories(detail) {
  const records = detail.memorias || [];
  const status = h("p", { role: "status", class: "vazio" });
  async function write(action, id) {
    status.textContent = "Salvando vínculo…";
    try {
      const response = await sendWrite("/api/memorias", { method: "POST",
        headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN },
        body: JSON.stringify({ acao: action, tarefa: detail.data.id, memoria: id, revision: detail.revision }) });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Não foi possível salvar o vínculo.");
      await openTask(detail.data.id, null, { recarga: true });
    } catch (error) {
      status.textContent = error.message;
    }
  }
  const picker = h("div", {});
  const add = h("button", { type: "button", class: "botao", onclick: async () => {
    add.disabled = true;
    try {
      const response = await fetch("/api/memorias", { headers: { "X-YABook-Token": TOKEN } });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Memória indisponível.");
      const linked = new Set(records.map((item) => item.id));
      const choices = result.filter((item) => !linked.has(item.id))
        .sort((a, b) => a.titulo.localeCompare(b.titulo, "pt-BR"));
      if (!choices.length) {
        status.textContent = "Nenhuma outra memória disponível.";
        return;
      }
      const select = h("select", { "aria-label": "Memória para vincular" },
        choices.map((item) => h("option", { value: item.id }, item.titulo)));
      picker.replaceChildren(select, h("button", { type: "button", class: "botao",
        onclick: () => write("vincular", select.value) }, "Salvar vínculo"));
      status.textContent = "";
      select.focus();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      add.disabled = false;
    }
  } }, "Vincular memória");
  return sideSection("Memórias relacionadas",
    records.length ? records.map((item) => h("div", { class: item.disponivel && !item.proposital ? "relacao duas-acoes" : "relacao" },
      item.disponivel ? h("a", { href: "/memoria?id=" + encodeURIComponent(item.id) }, item.titulo)
        : h("span", {}, item.titulo + " · indisponível"),
      item.disponivel && !item.proposital ? h("button", { type: "button", class: "botao",
        "aria-label": "Levar à pista " + item.titulo,
        title: "Vinculada pelo uso. Leve à pista para o agente receber esta tarefa junto com a memória.",
        onclick: () => write("vincular", item.id) }, "Levar à pista") : null,
      h("button", { type: "button", class: "botao", "aria-label": "Desvincular " + item.titulo,
        onclick: () => write("desvincular", item.id) }, "Desvincular")))
      : h("p", { class: "vazio" }, "Nenhuma memória vinculada."),
    add, picker, status);
}

// `recarga`: o próprio código relê o card aberto (salvou, descartou). Sem ela é a pessoa: o mesmo card, clicado de novo, fecha.
async function openTask(id, detail = null, { recarga = false } = {}) {
  if (!recarga) {
    const open = cardOpen(id);
    if (app.gestoVezes > 1 && (open || app.folhaFechada === "card:" + id)) return;  // o segundo clique de um clique duplo
    if (!leaveCard()) return;
    if (open && !app.gesto?.closest?.("#painel, dialog")) return closeSame();
  }
  app.painelLembretes = false;
  const panel = document.getElementById("painel");
  const request = beginPanel("card", "card:" + id, recarga);
  if (!detail) {
    panel.setAttribute("aria-busy", "true");
    fill(panel, panelHeader("Carregando tarefa…"), h("div", { class: "painel-corpo" }, loadingState()));
    focusPanel();
  }
  const revisionNow = () => app.estado.tarefas.find((t) => t.id === id)?.revision;
  const before = revisionNow();
  try {
    detail ??= await api("/api/tarefa/" + encodeURIComponent(id));
    if (request !== app.painelRequest) return;
    // Revisão do que está na tela: o rascunho feito aqui sai com ela, mesmo que o quadro se atualize depois.
    detail.base = !detail.revision || detail.revision === revisionNow() ? revisionNow() : before;
    const task = effectiveState().tarefas.find((t) => t.id === id) || detail.resumo;
    const data = { ...detail.data, ...task };
    const canEdit = !SNAPSHOT && !!TOKEN && data.tipo !== "pergunta";
    const editing = canEdit && app.editando;
    const draft = editing && app.rascunho.tarefas[id];
    if (draft) {
      const changed = new Set([...(draft.unset || []), ...Object.keys(draft.campos || {})]);
      for (const key of changed) if (!(key in task)) delete data[key];
    }
    const parent = data.pai ? effectiveState().tarefas.find((t) => t.id === data.pai) : null;
    const ref = issueRef(data);
    const parentRef = parent ? issueRef(parent) : null;
    const index = Object.fromEntries(effectiveState().tarefas.map((item) => [item.id, item]));
    const epic = (app.estado.epicos || []).find((e) => e.id === epicOf(data, index));
    const field = (name, value) => value ? h("div", { class: "campo-lateral" }, h("span", {}, name), h("span", {}, value)) : null;
    const { capturado = 0, informado = 0 } = detail.horas ?? {};
    const taskHours = data.tipo !== "pergunta" && detail.horas
      ? h("span", { title: `${recordedTime(capturado)} capturado + ${recordedTime(informado)} informado` },
          recordedTime(capturado + informado))
      : null;
    const childCount = detail.filhos?.length || 0;
    const childrenLabel = data.nivel === "epico" ? "Histórias" : "Itens";
    const goTo = (target, text) => h("button", { class: "link", type: "button", onclick: () => openTask(target.id) }, text || target.titulo);
    let editAction = null;
    if (editing) {
      editAction = draftExitButton({ id: "painel-descartar", class: "botao pequeno" });
    } else if (canEdit) {
      editAction = h("button", { class: "botao pequeno", type: "button", onclick: startEditing }, icon("editar"), "Editar");
    }
    fill(panel,
      panelHeader([
        completedTitleIcon(task),
        data.numero ? h("span", { class: "numero-issue" }, `@${data.numero} `) : null,
        data.titulo,
        ref ? [" ", h("span", { class: "numero-issue" }, `#${ref.number}`)] : null,
      ], editAction),
      h("div", { class: "faixa-estado" },
        stateLabel(task),
        // Status do fluxo e prazo ao lado do título; o painel lateral não repete o prazo.
        task.tipo !== "pergunta" ? h("span", { class: "selo neutro forte grande", title: "Status: etapa do fluxo" },
          h("span", { class: `status papel-${roleOf(data.coluna)}` }), columnName(data.coluna)) : null,
        data.prazo ? h("span", { class: "selo neutro forte grande" + (daysUntil(data.prazo) < 0 && !CLOSED.includes(task.papel) ? " vencido" : ""), title: "Prazo: " + fullDate(data.prazo) },
          icon("calendario"), cardDate(data.prazo)) : null,
        parent ? h("button", { class: "selo neutro forte grande", type: "button", onclick: () => openTask(parent.id) },
          stateIcon(parent), `Faz parte de: ${parent.titulo}${parentRef ? " #" + parentRef.number : ""}`) : null,
        task.codigo && (!ref || task.codigo !== ref.full) ? h("span", { class: "selo neutro forte grande" }, icon("repo"), task.codigo) : null,
        ref ? h("span", { class: "selo neutro forte grande" }, icon("repo"), ref.name) : null,
        effectivePriority(task) ? h("span", { class: "selo neutro forte grande", title: priorityReason(task) }, icon("bandeira"),
          `Prioridade ${effectivePriority(task)}` + (task.prioridade ? "" : ` · ${task.prioridade_regra.motivo}`)) : null,
        task.size ? h("span", { class: "selo neutro forte grande" }, "Tamanho ", sizeNumber(task)) : null,
        subjectBadge(task, effectiveState().tarefas, "selo neutro forte grande"),
        secondaryBadges(task, effectiveState().tarefas, "selo neutro grande"),
        workTypeBadge(task, "selo neutro forte grande"),
        task.pessoal ? h("span", { class: "selo cor-pink grande" }, "pessoal") : null),
      h("div", { class: "painel-colunas" },
        h("div", { class: "painel-principal" },
          h("div", { class: "comentario" },
            h("header", {}, h("strong", {}, label(data.tipo)),
              data.atualizada ? h("span", { class: "vazio" }, ` · atualizada ${when(data.atualizada)}`) : null,
              h("details", { class: "detalhes-tecnicos" }, h("summary", {}, "Detalhes técnicos"), h("code", {}, data.id))),
            h("div", { class: "comentario-corpo" },
              taskTextSection("descricao-tarefa", "Descrição", "livro", data.descricao, "Sem descrição."),
              data.tipo !== "pergunta" && task.papel === "concluido"
                ? taskTextSection("relatorio-conclusao", "Relatório de conclusão", "fechado",
                    data.relatorio_conclusao, "Nenhum relatório registrado.") : null,
              data.proximo_passo ? h("div", { class: "proximo-destaque" }, h("h3", {}, icon("seta"), "Próximo passo"), h("p", {}, data.proximo_passo)) : null,
              taskReminders(data.id),
              detail.body ? h("details", { class: "historico-agente" }, h("summary", {}, icon("historico"), "Histórico do agente"), h("div", { class: "markdown" }, taskDocument(detail.body))) : null)),
          data.tipo !== "pergunta" ? chatsSection(task, detail) : null,
          data.tipo !== "pergunta" ? modelUsageSection(detail.uso_modelos) : null,
          // Atalho fixo no rodapé enquanto a lista de filhas está fora da tela.
          childCount ? h("div", { class: "ir-filhos" },
            h("button", { class: "ir-filhos-botao", type: "button", title: `Ir para ${childrenLabel.toLowerCase()}`,
              onclick: () => document.getElementById("painel-filhos")?.scrollIntoView({ behavior: "smooth", block: "start" }) },
              `${childrenLabel} (${childCount})`, h("span", { class: "ir-filhos-seta" }, icon("descer")))) : null,
          childCount ? h("div", { class: "caixa", id: "painel-filhos" },
            h("header", {}, h("h3", {}, childrenLabel),
              epic && data.nivel === "epico" ? h("span", { class: "direita" }, segments(epic.concluidas, epic.historias)) : null),
            detail.filhos.map((child) => h("div", { class: "linha-caixa" }, stateIcon(child),
              goTo(child, [child.numero ? `@${child.numero}` : null, child.titulo].filter(Boolean).join(" · ")),
              h("span", { class: "selo neutro" }, h("span", { class: `status papel-${roleOf(child.coluna)}` }), columnName(child.coluna))))) : null,
          detail.complemento ? h("section", { class: "comentario documento-confidencial" }, h("header", {}, icon("cadeado"), h("strong", {}, "Complemento confidencial"), h("span", { class: "vazio" }, " · só nesta máquina")),
            h("div", { class: "comentario-corpo markdown" }, markdown(detail.complemento))) : null,
          Object.entries(detail.referencias || {}).map(([refName, text]) => h("section", { class: "comentario documento-confidencial" },
            h("header", {}, icon("cadeado"), h("strong", {}, "Referência confidencial"), h("span", { class: "vazio" }, "Só nesta máquina")),
            h("p", { class: "documento-origem" }, refName),
            h("div", { class: "comentario-corpo markdown" }, text ? markdown(text) : h("p", { class: "vazio" }, "Referência indisponível: arquivo não encontrado na base confidencial ou acesso fora da base.")))),
          detail.confidencial === "bloqueado" && !Object.keys(detail.referencias || {}).length
            ? h("p", { class: "vazio" }, "Complemento confidencial só na máquina que possui a base.") : null,
          editing ? h("div", { class: "comentario" },
            h("div", { class: "comentario-corpo" }, editForm(data, detail), archiveAction(data, detail))) : null),
        h("aside", { class: "painel-lateral" },
          sideSection("Campos",
            field("Status", h("span", { class: "selo neutro forte" }, h("span", { class: `status papel-${roleOf(data.coluna)}` }), columnName(data.coluna))),
            field("Tipo", label(data.tipo)),
            field("Destinatário", data.tipo === "pergunta" ? questionRecipient(data) : null),
            field("Enviada em", data.tipo === "pergunta" && data.enviada_em ? fullDate(data.enviada_em) : null),
            field("Máquina", data.maquina),
            field("Nível", data.nivel ? LEVEL[data.nivel][0] : null),
            field("Código", task.codigo),
            field("Horas", taskHours),
            field("Rodada", data.rodada > 1 ? `${data.rodada} (${data.rodada - 1} retorno${data.rodada > 2 ? "s" : ""} da validação)` : null),
            field("Concluída", task.papel === "concluido" && data.atualizada ? fmtDate(data.atualizada) : null),
            field("Desfecho", completionBadge(task)),
            field("Frente", planBadges(task).length ? planBadges(task) : null),
            field("Aguardando", task.aguardando && !CLOSED.includes(task.papel) ? `${task.aguardando} desde ${fmtDate(task.aguardando_desde || app.estado.hoje)}` : null),
            field("No status há", !CLOSED.includes(task.papel) && statusAge(task) >= 1 ? `${statusAge(task)} dia${statusAge(task) === 1 ? "" : "s"}` : null),
            field("Demanda", cardCode(task, effectiveState().tarefas, "demanda")),
            field("Projeto", cardCode(task, effectiveState().tarefas, "projeto")),
            field("Pessoal", task.pessoal ? (("pessoal_marcado" in task) ? "sim (marcado)" : "sim (calculado)") : (("pessoal_marcado" in task) ? "não (marcado)" : null))),
          sideSection("Relacionamentos",
            dependencyRows(data, effectiveState().tarefas, goTo),
            parent ? [h("span", { class: "vazio" }, "Faz parte de"), h("div", { class: "relacao" }, stateIcon(parent), goTo(parent),
              epic && data.nivel !== "epico" ? h("span", { class: "contador" }, `${epic.concluidas} / ${epic.historias}`) : null)] : null,
            (data.issue || []).length ? [h("span", { class: "vazio" }, "Issues"), (data.issue || []).map((i) => h("div", { class: "relacao" }, icon("aberto", "estado-aberto"), i))] : null,
            (() => {  // perguntas abertas desta tarefa, com acesso direto
              const asked = (effectiveState().tarefas || []).filter((t) => t.tipo === "pergunta" && t.sobre === data.id && !t.resposta);
              return asked.length ? [h("span", { class: "vazio" }, "Perguntas abertas"),
                asked.map((q) => h("div", { class: "relacao-pergunta", title: q.titulo }, icon("pergunta"),
                  h("div", {}, goTo(q), h("span", { class: "vazio" }, questionStatus(q)))))] : null;
            })()),
          !SNAPSHOT && !editing && task.tipo !== "pergunta" ? taskMemories(detail) : null,
          !SNAPSHOT && task.tipo !== "pergunta" ? taskMaterials(detail, editing) : null)));
    lockCard();
    watchChildList(panel);
    panel.setAttribute("aria-busy", "false");
    focusPanel();
    if (editing && detail.revision && detail.revision !== revisionNow()) readOpenForm();  // o Quadro ainda mostra o de antes
  } catch (error) {
    if (request !== app.painelRequest) return;
    // Na mesma folha: o "Voltar" continua valendo.
    fill(panel, panelHeader("Não foi possível abrir a tarefa"), h("div", { class: "painel-corpo" }, h("p", { class: "aviso erro", role: "alert" }, error.message),
      h("button", { class: "botao", type: "button", onclick: () => openTask(id) }, "Tentar novamente")));
    panel.setAttribute("aria-busy", "false");
    focusPanel();
  }
}

// Esconde o atalho para as filhas quando a própria lista já aparece na tela.
function watchChildList(panel) {
  app.filhosObserver?.disconnect();
  const jump = panel.querySelector(".ir-filhos");
  const list = panel.querySelector("#painel-filhos");
  if (!jump || !list || typeof IntersectionObserver !== "function") return;
  app.filhosObserver = new IntersectionObserver(([entry]) => jump.classList.toggle("oculto", entry.isIntersecting), { threshold: 0.05 });
  app.filhosObserver.observe(list);
}

// Lembretes (#610) ---------------------------------------------------------------
// O registro vem da #609: aqui só o sino, o aviso ao abrir, a notificação e a lista.
const REMINDER_GROUPS = [["maquina", "Esta máquina"], ["epico", "Épicos"], ["tarefa", "Tarefas"], ["agente", "Agentes"]];
const REMINDERS_SEEN = "yabook.lembretes.vistos";

function seenReminders() {
  try { return new Set(JSON.parse(localStorage.getItem(REMINDERS_SEEN) || "[]")); } catch (e) { return new Set(); }
}

async function postReminder(body) {
  const response = await sendWrite("/api/lembretes", { method: "POST",
    headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN }, body: JSON.stringify(body) });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || response.statusText);
  return result;
}

async function loadReminders() {
  if (SNAPSHOT) return;
  try {
    const data = await api("/api/lembretes");
    app.lembretes = data.lembretes || [];
    waitReminder(data.proximo);
  } catch (error) {
    return;
  }
  renderBell();
  warnNewReminders();
  const panel = document.getElementById("painel");
  if (app.painelLembretes && !panel.hidden) openReminders(false);
}

// Lembrete adiado (#820): confere o relógio a cada minuto, porque um timer longo atrasa quando a máquina dorme.
function waitReminder(next) {
  clearTimeout(app.esperaLembrete);
  const wait = Date.parse(next) - Date.now();
  if (Number.isNaN(wait)) return;
  app.esperaLembrete = setTimeout(() => {
    if (Date.parse(next) > Date.now()) return waitReminder(next);
    waitReminder(new Date(Date.now() + 60000).toISOString());  // nova tentativa se a leitura falhar
    return loadReminders();
  }, Math.min(Math.max(wait, 0), 60000));
}

// Lembrete para agente de outra máquina (#858) fica na lista, sem contar no sino nem avisar aqui.
function remindersHere() {
  return (app.lembretes || []).filter((item) => !item.outra_maquina);
}

function renderBell() {
  const bell = document.getElementById("sino");
  const counter = document.getElementById("sino-contador");
  const total = remindersHere().length;
  bell.hidden = SNAPSHOT || !TOKEN;
  if (!bell.dataset.pronto) {
    bell.dataset.pronto = "1";
    bell.prepend(icon("sino"));
    bell.addEventListener("click", () => openReminders(true));
  }
  counter.hidden = !total;
  counter.textContent = total > 99 ? "99+" : String(total);
  const label = total ? `Lembretes: ${total} pendente${total > 1 ? "s" : ""}` : "Lembretes: nenhum pendente";
  bell.setAttribute("aria-label", label);
  bell.title = label;
  bell.classList.toggle("ativo", total > 0);
}

const reminderMessage = (items) => (items.length === 1 ? "Novo lembrete: " + items[0].texto : `${items.length} lembretes novos neste quadro`);

function markRemindersSeen(items) {
  const keep = new Set((app.lembretes || []).map((item) => item.id));
  const stored = new Set([...seenReminders(), ...items.map((item) => item.id)].filter((id) => keep.has(id)));
  try { localStorage.setItem(REMINDERS_SEEN, JSON.stringify([...stored])); } catch (e) { /* sem armazenamento: avisa de novo */ }
}

// Com um painel aberto, o aviso na tela espera ele fechar; o sino e a notificação do sistema não esperam.
function warnNewReminders() {
  const seen = seenReminders(), told = app.lembretesAvisados ||= new Set(), held = app.lembretesSeguros || [];
  const fresh = remindersHere().filter((item) => !seen.has(item.id) || held.includes(item.id));
  const untold = fresh.filter((item) => !told.has(item.id));
  if (untold.length) {
    untold.forEach((item) => told.add(item.id));
    postReminder({ acao: "aviso", ids: untold.map((item) => item.id) }).catch(() => {});
    if ("Notification" in window && Notification.permission === "granted") {
      try { new Notification("YABook Tasks", { body: reminderMessage(untold), tag: "yabook-lembretes" }); } catch (e) { /* aviso na tela basta */ }
    }
  }
  if (!fresh.length || document.getElementById("painel")?.hidden === false) return;
  app.lembretesSeguros = [];
  markRemindersSeen(fresh);
  app.avisoNaTela = { node: showReminderToast(reminderMessage(fresh), fresh.length), ids: fresh.map((item) => item.id) };
}

// Aviso que já estava na tela quando o painel abriu: sai e volta quando ele fechar.
function holdReminderToast() {
  if (!app.avisoNaTela?.node.isConnected) return;
  app.avisoNaTela.node.remove();
  app.lembretesSeguros = app.avisoNaTela.ids;
}

function showReminderToast(message, count) {
  document.querySelector(".aviso-lembrete")?.remove();
  const toast = h("div", { class: "aviso-lembrete", role: "alert" }, icon("sino"),
    h("span", {}, message),
    h("button", { class: "botao pequeno", type: "button", onclick: () => { toast.remove(); openReminders(true); } },
      count > 1 ? "Ver lembretes" : "Abrir"),
    h("button", { class: "botao-icone discreto", type: "button", "aria-label": "Dispensar aviso", title: "Dispensar",
      onclick: () => toast.remove() }, icon("fechar")));
  document.body.append(toast);
  return toast;
}

function reminderTarget(item) {
  const target = item.destino || {};
  if (item.item) {
    const text = (item.item.numero ? `@${item.item.numero} ` : "") + (item.item.titulo || item.item.id);
    return h("button", { class: "link", type: "button", onclick: () => openTask(item.item.id) }, text);
  }
  if (target.tipo === "maquina") return target.valor === "qualquer" ? "qualquer máquina" : "máquina " + target.valor;
  if (item.agente) {
    const front = item.agente.frente;
    const ref = item.agente.referencia || `$${item.agente.numero}`;
    if (!front) return ref;
    return [`${ref} · `, h("button", { class: "link", type: "button", onclick: () => openTask(front.id) },
      (front.numero ? `@${front.numero} ` : "") + (front.titulo || front.id))];
  }
  return `${target.tipo} ${target.valor}`;
}

// Lembrete por agente (#730): aguardando a próxima mensagem do chat do `$n` ou já entregue nele.
function reminderDelivery(item) {
  if (!("entrega" in item)) return null;
  if (!item.entrega) return " · aguardando entrega no chat";
  const when = new Date(item.entrega.ts);
  const date = isNaN(when) ? "" : " em " + when.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
  return ` · entregue no ${item.entrega.provedor || "chat"}${date}`;
}

function reminderEntry(item, { compact = false } = {}) {
  const act = async (action) => {
    try {
      await postReminder({ acao: action, id: item.id });
      announce(action === "concluir" ? "Lembrete concluído" : "Lembrete marcado como lido; continua pendente até concluir");
      await loadReminders();
      if (!compact && app.painelLembretes) openReminders(false);
      else if (compact && app.painelTarefa && !unapplied()) openTask(app.painelTarefa, null, { recarga: true });
    } catch (error) {
      announce("Falha no lembrete: " + error.message);
    }
  };
  const origin = item.tarefa
    ? ["de ", h("button", { class: "link", type: "button", onclick: () => openTask(item.tarefa.id) },
        (item.tarefa.numero ? `@${item.tarefa.numero} ` : "") + (item.tarefa.titulo || item.tarefa.id))]
    : null;
  return h("li", { class: "lembrete" + (item.lido ? " lido" : "") },
    h("p", { class: "lembrete-texto" }, item.texto),
    h("p", { class: "lembrete-meta" },
      compact ? null : ["Para ", reminderTarget(item), " · "],
      origin, origin ? " · " : null,
      `criado em ${item.origem_maquina || "?"}`,
      item.autor?.agente_id ? ` por $${item.autor.agente_id}` : item.origem === "agente" ? " pelo agente" : "",
      reminderDelivery(item), item.lido ? " · lido" : ""),
    h("div", { class: "lembrete-acoes" },
      item.lido ? null : h("button", { class: "botao pequeno", type: "button", onclick: () => act("ler") }, "Marcar como lido"),
      h("button", { class: "botao pequeno", type: "button", onclick: () => act("concluir") }, icon("tarefa"), "Concluir")));
}

function taskReminders(id) {
  app.painelTarefa = id;
  const items = (app.lembretes || []).filter((item) => ["tarefa", "epico"].includes(item.destino?.tipo) && item.destino.valor === id);
  if (!items.length) return null;
  return h("section", { class: "lembretes-tarefa", "aria-label": "Lembretes deste item" },
    h("h3", {}, icon("sino"), items.length > 1 ? `${items.length} lembretes` : "Lembrete"),
    h("ul", { class: "lembretes-lista" }, items.map((item) => reminderEntry(item, { compact: true }))));
}

function notificationControl() {
  if (!("Notification" in window)) return h("p", { class: "vazio" }, "Este navegador não oferece notificação do sistema; o aviso na tela continua.");
  if (Notification.permission === "granted") return h("p", { class: "vazio" }, "Notificação do sistema ativada.");
  if (Notification.permission === "denied") return h("p", { class: "vazio" }, "Notificação bloqueada no navegador; o aviso na tela continua.");
  return h("button", { class: "botao pequeno", type: "button", onclick: async () => {
    const result = await Notification.requestPermission().catch(() => "default");
    if (result !== "default") postReminder({ acao: result === "granted" ? "notificacao_permitida" : "notificacao_negada" }).catch(() => {});
    openReminders(false);
  } }, icon("sino"), "Ativar notificação do sistema");
}

function openReminders(fromBell) {
  const panel = document.getElementById("painel");
  if (fromBell) {
    if (!leaveCard()) return;
    beginPanel();
    postReminder({ acao: "sino" }).catch(() => {});
  }
  app.painelLembretes = true;
  app.painelTarefa = null;
  const items = app.lembretes || [];
  app.lembretesSeguros = [];  // a pessoa está vendo a lista: não avisa de novo ao fechar
  markRemindersSeen(remindersHere());
  const groups = REMINDER_GROUPS.map(([kind, title]) => [title, items.filter((item) => item.destino?.tipo === kind)])
    .filter(([, list]) => list.length);
  fill(panel, panelHeader([icon("sino"), " Lembretes"]),
    h("div", { class: "painel-corpo" },
      items.length ? groups.map(([title, list]) => h("section", { class: "lembretes-grupo" },
        h("h3", {}, `${title} (${list.length})`),
        h("ul", { class: "lembretes-lista" }, list.map((item) => reminderEntry(item)))))
        : emptyState("Nenhum lembrete pendente", "Os lembretes desta máquina, das tarefas, dos épicos e dos agentes aparecem aqui."),
      h("div", { class: "lembretes-notificacao" }, notificationControl())));
  if (fromBell) focusPanel();
}

// Ficha do agente (#738): frente, tarefas recentes, chats e lembretes.
async function openAgent(key, origin = "") {
  if (!leaveCard()) return;
  app.painelLembretes = false;
  app.painelTarefa = null;
  const panel = document.getElementById("painel");
  const request = beginPanel();
  fill(panel, panelHeader("Carregando agente…"), h("div", { class: "painel-corpo" }, loadingState()));
  focusPanel();
  let data;
  try {
    data = await api("/api/agente/" + encodeURIComponent(key));
    postAgent({ acao: "abrir", agente: data.chave || key, origem: origin }).catch(() => {});
  } catch (error) {
    if (request === app.painelRequest) fill(panel, panelHeader("Agente"), h("div", { class: "painel-corpo" }, emptyState("Agente indisponível", error.message)));
    return;
  }
  if (request !== app.painelRequest) return;
  const agent = data.agente || {};
  const taskLink = (item) => item ? h("button", { class: "link", type: "button", onclick: () => openTask(item.id) },
    (item.numero ? `@${item.numero} ` : "") + (item.titulo || item.id)) : "—";
  const front = data.frente;
  const reminders = (app.lembretes || []).filter((item) => item.agente && item.agente.chave === data.chave);
  fill(panel, panelHeader([h("span", { class: "agente-numero" }, `$${agent.numero}`), " · ", front ? front.titulo : "Agente"]),
    h("div", { class: "painel-corpo ficha-agente" },
      h("section", { class: "caixa" }, h("header", {}, icon("tarefa"), h("h3", {}, "Frente")),
        h("p", {}, taskLink(front), agent.estado && agent.estado !== "ativo" ? ` · ${agent.estado}` : ""),
        front?.proximo_passo ? h("p", { class: "vazio" }, "Próximo passo: " + front.proximo_passo) : null,
        front?.registro?.length ? h("ul", { class: "agente-registro" }, front.registro.map((line) => h("li", {}, line.replace(/^- /, "")))) : null),
      modelUsageSection(data.uso_modelos),
      data.tarefas_recentes?.length ? h("section", { class: "caixa" }, h("header", {}, icon("historico"), h("h3", {}, "Tarefas recentes")),
        h("ul", {}, data.tarefas_recentes.map((item) => h("li", {}, taskLink(item))))) : null,
      h("section", { class: "caixa" }, h("header", {}, icon("usuario"), h("h3", {}, "Chats")),
        data.aviso_concorrente ? h("p", { class: "aviso" }, "Mais de um chat usou este agente nas últimas 2 horas.") : null,
        (data.chats || []).length ? h("ul", {}, data.chats.map((chat) => h("li", {}, h("strong", {}, agentName(chat.provedor)),
          ` · ${chat.maquina || "?"}`, chat.ultimo || chat.desde ? h("span", { class: "vazio", title: when(chat.ultimo || chat.desde) }, " · " + agentAgo(chat.ultimo || chat.desde)) : null)))
          : h("p", { class: "vazio" }, "Nenhum chat vinculado.")),
      h("section", { class: "caixa" }, h("header", {}, icon("sino"), h("h3", {}, `Lembretes (${reminders.length})`)),
        reminders.length ? h("ul", { class: "lembretes-lista" }, reminders.map((item) => reminderEntry(item, { compact: true })))
          : h("p", { class: "vazio" }, "Nenhum lembrete para este agente."))));
}

async function postAgent(body) {
  const response = await sendWrite("/api/agente", { method: "POST",
    headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN }, body: JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}

// Tela Conversas (#859): só leitura. Barra com as conversas recentes, colunas com as últimas mensagens
// e o botão Abrir. O texto vem do histórico local a cada consulta e não fica guardado na página.
const CHAT_SCOPES = [["trabalho", "Trabalho"], ["pessoal", "Pessoal"], ["tudo", "Tudo"]];
const CHAT_GROUPS = [["espera", "Esperando você"], ["trabalhando", "Trabalhando"], ["terceiro", "Aguardando terceiro"], ["lida", "Já lidas"]];
const CHAT_PLACES = { vscode: "VS Code", terminal: "Claude Code no terminal", codex: "Codex" };
const CHAT_REFRESH = 5000;  // coluna trabalhando: o texto novo no meio do turno não gera aviso do servidor

function chatKey(chat) {
  return `${chat.agente}:${chat.conversa}`;
}

function chatPref(key, fallback) {
  try {
    const value = JSON.parse(pref("conversas." + key, "null"));
    return value && typeof value === "object" ? value : fallback;
  } catch {
    return fallback;
  }
}

function chatScope() {
  const value = pref("conversas.recorte", "trabalho");
  return CHAT_SCOPES.some(([key]) => key === value) ? value : "trabalho";
}

// A resposta espera pela pessoa até ser marcada como lida ou respondida.
function chatGroup(chat, read) {
  if (chat.estado === "trabalhando") return "trabalhando";
  if (chat.estado === "precisa de voce") return "espera";
  if (chat.aguardando === "limite de uso") return "terceiro";
  if (!(read[chatKey(chat)] >= Date.parse(chat.ts))) return "espera";
  return chat.estado === "aguardando" ? "terceiro" : "lida";
}

function chatsIn(chats, scope) {
  return scope === "tudo" ? chats : chats.filter((chat) => Boolean(chat.pessoal) === (scope === "pessoal"));
}

// Quem espera pela pessoa vem primeiro; dentro do grupo, a mais recente.
function orderChats(chats, read) {
  const position = (chat) => CHAT_GROUPS.findIndex(([key]) => key === chatGroup(chat, read));
  return [...chats].sort((a, b) => position(a) - position(b) || Date.parse(b.ts) - Date.parse(a.ts));
}

function chatTitle(chat) {
  return chat.titulo_chat || chat.titulo || "Conversa sem título";
}

function chatTip(chat, read) {
  const group = CHAT_GROUPS.find(([key]) => key === chatGroup(chat, read))[1];
  const state = chat.estado === "aguardando" && chat.aguardando ? `${group}: ${chat.aguardando}` : group;
  return [chatTitle(chat), `${state} · ${agentAgo(chatSince(chat))}`,
    chat.tarefa ? `${chat.numero ? `@${chat.numero} ` : ""}${chat.titulo || chat.tarefa}` : "Sem task",
    CHAT_PLACES[chat.onde] ? "Última vez em: " + CHAT_PLACES[chat.onde] : null,
    chat.resultado ? "\n" + chat.resultado : null, chat.proxima_etapa ? "Próxima etapa: " + chat.proxima_etapa : null].filter(Boolean).join("\n");
}

async function chatRequest(path, body) {
  const response = await fetch(path, { method: body ? "POST" : "GET", body: body ? JSON.stringify(body) : undefined,
    headers: { Accept: "application/json", "X-YABook-Token": TOKEN, ...(body ? { "Content-Type": "application/json" } : {}) } });
  const data = await response.json();
  if (response.status === 403 && /Token da página/.test(data.error || "") && !sessionStorage.getItem("yabook.recarregou")) {
    sessionStorage.setItem("yabook.recarregou", "1");
    location.reload();
  } else if (response.ok) sessionStorage.removeItem("yabook.recarregou");
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}

function createChats() {
  const bar = h("div", { class: "chats-barra", role: "group", "aria-label": "Conversas" });
  const scopes = h("div", { class: "contexto chats-recortes", role: "group", "aria-label": "Recorte das conversas" });
  const list = h("div", { class: "chats-lista", role: "group", "aria-label": "Lista completa de conversas", hidden: true });
  const columns = h("div", { class: "chats-colunas" });
  const tip = h("div", { class: "chats-dica", role: "tooltip", hidden: true });
  const toggle = h("button", { class: "botao-icone discreto", type: "button", "aria-label": "Lista completa de conversas", "data-dica": "Lista completa",
    onclick: () => { if (pref("conversas.lista", "") === "fixa") setPref("conversas.lista", ""); else app.chats.listOpen = !app.chats.listOpen; drawChats(); } }, icon("lista"));
  const node = h("section", { class: "chats", "aria-label": "Conversas" },
    h("div", { class: "chats-topo" }, toggle, scopes, bar), h("div", { class: "chats-area" }, list, columns), tip);
  const show = (event) => {
    const target = event.target.closest?.("[data-dica]");
    tip.hidden = !target;
    if (!target) return;
    tip.textContent = target.dataset.dica;
    const box = target.getBoundingClientRect();
    tip.style.left = Math.max(8, Math.min(box.left, innerWidth - tip.offsetWidth - 8)) + "px";
    tip.style.top = (box.bottom + tip.offsetHeight + 12 > innerHeight ? box.top - tip.offsetHeight - 6 : box.bottom + 6) + "px";
  };
  node.addEventListener("mouseover", show);
  node.addEventListener("focusin", show);
  node.addEventListener("mouseleave", () => { tip.hidden = true; });
  node.addEventListener("focusout", () => { tip.hidden = true; });
  node.addEventListener("click", (event) => {
    if (app.chats.listOpen && !event.target.closest(".chats-lista, .chats-topo > .botao-icone")) { app.chats.listOpen = false; drawChats(); }
  });
  node.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && app.chats.listOpen) { event.stopPropagation(); app.chats.listOpen = false; drawChats(); toggle.focus(); }
  });
  app.chats = { node, bar, scopes, list, toggle, columns, items: null, views: new Map(), listOpen: false };
  setInterval(() => {
    if (currentView() !== "conversas" || document.hidden) return;
    for (const view of app.chats.views.values()) if (view.chat.estado === "trabalhando" && view.node.isConnected) loadChatMessages(view);
  }, CHAT_REFRESH);
}

async function loadChats() {
  const state = app.chats, request = state.request = (state.request || 0) + 1;
  try {
    const items = (await chatRequest("/api/conversas/lista")).conversas || [];
    if (request !== state.request) return;
    state.items = items;
    state.error = null;
  } catch (error) {
    if (request !== state.request) return;
    state.error = error.message;
  }
  drawChats();
  for (const view of state.views.values()) loadChatMessages(view);
  const scope = chatScope();
  if (state.recorded !== scope) {  // uma contagem por abertura ou troca de recorte
    state.recorded = scope;
    chatRequest("/api/conversas", { acao: "abertura", recorte: scope }).catch(() => {});
  }
}

function openChats(visible, read) {
  const saved = chatPref("abertas", null);
  return Array.isArray(saved) ? saved : orderChats(visible, read).slice(0, 3).map(chatKey);
}

function toggleChat(key) {
  const read = chatPref("lidas", {}), open = openChats(chatsIn(app.chats.items, chatScope()), read);
  setPref("conversas.abertas", JSON.stringify(open.includes(key) ? open.filter((item) => item !== key) : [...open, key]));
  drawChats();
  for (const view of app.chats.views.values()) if (!view.loaded) loadChatMessages(view);
}

function markChatsRead(chats) {
  const recent = new Set(app.chats.items.map(chatKey));
  const read = Object.fromEntries(Object.entries(chatPref("lidas", {})).filter(([key]) => recent.has(key)));
  for (const chat of chats) {
    read[chatKey(chat)] = Date.now();
    chatRequest("/api/conversas", { acao: "lida" }).catch(() => {});
  }
  setPref("conversas.lidas", JSON.stringify(read));
  drawChats();
}

function drawChats() {
  const state = app.chats;
  if (!state.items) {
    fill(state.columns, state.error ? emptyState("Conversas indisponíveis", state.error) : loadingState());
    return;
  }
  const read = chatPref("lidas", {}), scope = chatScope(), visible = orderChats(chatsIn(state.items, scope), read);
  const open = openChats(visible, read), focused = state.node.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
  fill(state.scopes, CHAT_SCOPES.map(([key, label]) => {
    const waiting = chatsIn(state.items, key).filter((chat) => chatGroup(chat, read) === "espera").length;
    return h("button", { type: "button", class: "contexto-opcao", "aria-pressed": String(key === scope), "data-focus": "recorte-" + key,
      "aria-label": waiting ? `${label}, ${waiting} esperando você` : label,
      onclick: () => { setPref("conversas.recorte", key); drawChats(); loadChats(); } }, label, waiting ? h("span", { class: "chats-espera" }, String(waiting)) : null);
  }));
  const entry = (chat, cls, ...extra) => h("button", { type: "button", class: `${cls} chat-${chatGroup(chat, read)}`, "data-focus": cls + chatKey(chat),
    "aria-pressed": String(open.includes(chatKey(chat))), "data-dica": cls === "chat-aba" ? chatTip(chat, read) : null, onclick: () => toggleChat(chatKey(chat)) },
    h("span", { class: "chat-ponto", "aria-hidden": "true" }), h("span", { class: "chat-nome" }, chatTitle(chat)), ...extra);
  const pinned = pref("conversas.lista", "") === "fixa";
  state.bar.hidden = pinned;
  fill(state.bar, visible.map((chat) => entry(chat, "chat-aba")));
  state.list.hidden = !(pinned || state.listOpen);
  state.list.classList.toggle("fixa", pinned);
  state.toggle.setAttribute("aria-expanded", String(!state.list.hidden));
  const scroll = state.list.scrollTop;
  fill(state.list, h("button", { class: "botao pequeno", type: "button", "aria-pressed": String(pinned), "data-focus": "fixar",
    onclick: () => { setPref("conversas.lista", pinned ? "" : "fixa"); state.listOpen = false; drawChats(); } }, pinned ? "Soltar a lista" : "Fixar ao lado"),
    CHAT_GROUPS.map(([key, label]) => {
      const group = visible.filter((chat) => chatGroup(chat, read) === key);
      const unread = key === "espera" ? group.filter((chat) => chat.estado !== "precisa de voce") : [];
      return group.length ? [h("div", { class: "chats-grupo" }, h("h3", {}, `${label} · ${group.length}`),
        unread.length > 1 ? h("button", { class: "link", type: "button", onclick: () => markChatsRead(unread) }, "Marcar respostas como lidas") : null),
        group.map((chat) => entry(chat, "chat-linha", h("small", {}, `${chat.numero ? `@${chat.numero}` : "Sem task"} · ${agentAgo(chatSince(chat))}`)))] : null;
    }));
  state.list.scrollTop = scroll;
  const shown = open.map((key) => visible.find((chat) => chatKey(chat) === key)).filter(Boolean);
  for (const key of state.views.keys()) if (!shown.some((chat) => chatKey(chat) === key)) state.views.delete(key);
  for (const chat of shown) {
    const key = chatKey(chat);
    if (!state.views.has(key)) state.views.set(key, createChatColumn(key));
    drawChatHead(state.views.get(key), chat, read);
  }
  const nodes = shown.map((chat) => state.views.get(chatKey(chat)).node);
  // Só troca os nós quando as colunas mudam: recolocar o mesmo nó zeraria a rolagem dele.
  if (!nodes.length) fill(state.columns, visible.length ? emptyState("Nenhuma conversa aberta", "Escolha uma ou mais conversas na barra de cima.")
    : emptyState("Nenhuma conversa neste recorte", "Aparecem aqui as conversas das últimas 12 horas nesta máquina."));
  else if (nodes.length !== state.columns.children.length || nodes.some((node, index) => state.columns.children[index] !== node)) {
    const positions = nodes.map((node) => node.querySelector(".chat-mensagens").scrollTop);
    fill(state.columns, nodes);
    nodes.forEach((node, index) => { node.querySelector(".chat-mensagens").scrollTop = positions[index]; });
  }
  if (focused) [...state.node.querySelectorAll("[data-focus]")].find((node) => node.dataset.focus === focused)?.focus({ preventScroll: true });
}

function createChatColumn(key) {
  const head = h("header", { class: "chat-cabecalho" });
  const body = h("div", { class: "chat-mensagens markdown", tabindex: "0", role: "region", "aria-label": "Últimas mensagens e respostas" },
    h("p", { class: "vazio" }, "Carregando…"));
  return { key, head, body, node: h("article", { class: "chat-coluna" }, head, body), chat: null, loaded: "", expanded: new Set() };
}

function drawChatHead(view, chat, read) {
  view.chat = chat;
  const group = chatGroup(chat, read), name = chatTitle(chat), key = chatKey(chat);
  view.node.className = `chat-coluna chat-${group}`;
  view.node.setAttribute("aria-label", name);
  fill(view.head, h("span", { class: "chat-ponto", "aria-hidden": "true" }),
    h("h2", { tabindex: "0", "data-dica": chatTip(chat, read), "data-focus": "nome" + key }, name),
    chat.tarefa ? h("button", { class: "botao pequeno", type: "button", "data-dica": chat.titulo || chat.tarefa, "data-focus": "task" + key,
      "aria-label": `Abrir a task ${chat.numero ? "@" + chat.numero : chat.titulo}`, onclick: () => openTask(chat.tarefa) }, chat.numero ? `@${chat.numero}` : "Task")
      : h("span", { class: "chat-sem-task" }, "Sem task"),
    h("button", { class: "botao pequeno", type: "button", "data-focus": "abrir" + key, "aria-label": "Abrir a conversa " + name,
      "data-dica": CHAT_PLACES[chat.onde] ? `Abrir em: ${CHAT_PLACES[chat.onde]}` : "Abrir a conversa", onclick: (event) => openChat(chat, event.currentTarget) }, "Abrir"),
    group === "espera" && chat.estado !== "precisa de voce" ? h("button", { class: "botao-icone discreto", type: "button", "data-dica": "Marcar como lida",
      "aria-label": "Marcar como lida", "data-focus": "lida" + key, onclick: () => markChatsRead([chat]) }, icon("check")) : null,
    h("button", { class: "botao-icone discreto", type: "button", "aria-label": "Fechar a coluna", "data-dica": "Fechar a coluna", onclick: () => toggleChat(key) }, icon("fechar")));
}

async function loadChatMessages(view) {
  let data;
  try {
    data = await chatRequest(`/api/conversas/mensagens?agente=${encodeURIComponent(view.chat.agente)}&conversa=${encodeURIComponent(view.chat.conversa)}`);
  } catch (error) {
    data = { disponivel: false, turnos: [], motivo: error.message };
  }
  const working = view.chat.estado === "trabalhando", mark = JSON.stringify([data, working]);
  if (mark === view.loaded) return;
  view.loaded = mark;
  const body = view.body, turns = data.turnos, last = turns[turns.length - 1];
  const moved = view.turn === last?.ts && Math.abs(body.scrollTop - (view.position || 0)) > 4, before = body.scrollTop;
  const answer = (turn, current) => [h("div", { class: "chat-pessoa" }, turn.pessoa),
    turn.resposta ? h("div", { class: "chat-resposta" }, markdown(turn.resposta)) : null,
    current && working ? h("p", { class: "vazio" }, "Trabalhando…") : turn.resposta ? null : h("p", { class: "vazio" }, "Sem resposta em texto.")];
  const current = last ? h("div", { class: "chat-atual" }, answer(last, true)) : null;
  fill(body, turns.slice(0, -1).map((turn) => h("details", { open: view.expanded.has(turn.ts),
    ontoggle: (event) => { view.expanded[event.currentTarget.open ? "add" : "delete"](turn.ts); } },
    h("summary", {}, turn.pessoa.replace(/\s+/g, " ").slice(0, 160)), h("div", {}, answer(turn, false)))),
    current || h("p", { class: "vazio" }, data.motivo || "Nenhuma mensagem encontrada no fim do histórico desta conversa."));
  // Mensagem nova começa a ser lida pelo início; quem já rolou a coluna continua onde estava.
  body.scrollTop = moved ? before : current ? current.offsetTop - 8 : 0;
  view.turn = last?.ts;
  if (!moved) view.position = body.scrollTop;
}

async function openChat(chat, button) {
  button.disabled = true;
  try {
    const result = await chatRequest("/api/conversas", { acao: "abrir", agente: chat.agente, conversa: chat.conversa });
    if (result.modo === "link") location.href = result.url;
    else if (result.modo === "comando") {
      await copy(result.texto, button);
      announce("Comando copiado. Cole no terminal para continuar a conversa.");
    } else announce(result.modo === "editor" ? "Abrindo no VS Code" : result.texto);
  } catch (error) {
    announce("Não foi possível abrir: " + error.message);
  } finally {
    button.disabled = false;
  }
}

// Uso das contas do Claude (#815): real ou estimado, idade da leitura, renovação e meta do dia da reserva.
function usageCard(account, connected) {
  const share = (value) => String(Math.round(value)) + "%";
  const known = account.estado !== "sem_dados";
  const short = account.curta;
  return h("li", { class: "caixa uso-conta" },
    h("div", { class: "agente-item-topo" }, h("strong", {}, account.nome),
      account.usar_agora ? h("span", { class: "selo cor-green" }, "usar agora") : null,
      account.reserva ? h("span", { class: "selo neutro" }, "reserva") : null,
      connected ? h("span", { class: "selo neutro" }, "conectada") : null),
    h("p", {}, !known ? "Sem dados" : account.estado === "real" ? `${share(account.usado)} da semana` : `Estimativa: ${share(account.usado)} da semana`),
    known ? h("div", { class: "uso-barra", "aria-hidden": "true" }, h("i", { style: `width:${Math.min(100, account.usado)}%` })) : null,
    account.meta ? h("p", {}, `Hoje: ${share(account.meta.usado_hoje)} de ${share(account.meta.pontos)} da meta`) : null,
    h("p", { class: "vazio" }, short ? ["5 horas: ", share(short.usado), " · ", readAt(short)] : "5 horas: sem dados"),
    h("p", { class: "vazio" }, [
      account.renova ? `Renova ${new Date(account.renova).toLocaleString("pt-BR", { weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}${account.renova_aproximada ? " (aproximado)" : ""}` : "Renovação desconhecida",
      account.leitura ? `${account.leitura.antiga ? "leitura antiga" : "leitura"}: ${share(account.leitura.usado)} às ${clockTime(account.lido)}, ${agentAgo(account.lido)}` : known ? "sem leitura real depois da renovação" : null,
      account.sem_calibragem ? "gasto novo ainda sem calibração" : null].filter(Boolean).join(" · ")));
}

function usagePanel(data) {
  const unnamed = data.sem_nome?.length || 0;
  return h("section", { "aria-label": "Uso das contas do Claude" },
    h("ul", { class: "uso-contas" }, (data.contas || []).map((account) => usageCard(account, account.conta === data.conectada))),
    unnamed ? h("p", { class: "vazio" }, `${unnamed} conta(s) sem nome nesta leitura: peça ao agente para nomear com task uso conta.`) : null);
}

function panelHeader(title, action = null) {
  const close = h("button", { class: "botao-icone discreto", type: "button", title: "Fechar", "aria-label": "Fechar painel", onclick: leavePanel }, icon("fechar"));
  const back = app.voltar ? h("div", { class: "painel-voltar" }, h("button", { class: "botao pequeno", type: "button", onclick: backToSheet }, "‹ Voltar")) : null;
  return h("div", { class: "painel-topo" }, back, h("h2", { id: "painel-titulo", tabindex: "-1" }, title),
    action ? h("div", { class: "painel-topo-acoes" }, action, close) : close);
}

function backToSheet() {
  const { chave, nos, rolagem, alvo } = app.voltar, panel = document.getElementById("painel");
  if (!leaveCard()) return;
  beginPanel("folha", chave);
  panel.setAttribute("aria-busy", "false");
  panel.replaceChildren(...nos);
  panel.scrollTop = rolagem;
  if (alvo?.isConnected) alvo.focus({ preventScroll: true }); else focusPanel();
}

// `same`: a mesma folha, lida de novo. A origem do foco, o lado e o "Voltar" ficam como estavam.
function beginPanel(kind = "", key = "", same = false) {
  const panel = document.getElementById("painel");
  holdReminderToast();
  const focused = document.activeElement;
  if (!same && focused && focused !== document.body && !focused.closest("#painel, #painel-borda")) app.painelOrigem = focused;
  // Um link de dentro do card, ou de um anexo aberto por cima, não muda o painel de onde a pessoa veio.
  const inside = same || app.gesto?.closest?.("#painel, dialog") && !panel.hidden;
  if (!inside) app.painelDe = app.gesto?.closest?.(".pn")?.id || "";
  // O card aberto de dentro dos detalhes de um agente guarda a volta: os mesmos nós, com a rolagem e o que estava aberto.
  if (!inside || kind !== "card") app.voltar = null;
  else if (panel.dataset.tipo === "folha") app.voltar = { chave: app.folha, nos: [...panel.childNodes], rolagem: panel.scrollTop, alvo: app.gesto };
  panel.dataset.tipo = kind;
  app.folha = key;
  app.painelRequest = (app.painelRequest || 0) + 1;
  clearTimeout(app.painelFechando);
  app.abrindoPainel = true;
  setTimeout(() => { app.abrindoPainel = false; }, 0);
  panel.hidden = false;
  placePanel();
  panel.scrollTop = 0;
  panel.classList.remove("fechando");
  markOpened();
  requestAnimationFrame(() => { if (!panel.hidden && !panel.classList.contains("fechando")) panel.classList.add("aberto"); });
  return app.painelRequest;
}

function focusPanel() {
  const panel = document.getElementById("painel");
  const title = panel.querySelector("#painel-titulo");
  if (title) title.focus({ preventScroll: true });
}

function closePanel(restoreFocus = true) {
  closePreview();
  const panel = document.getElementById("painel");
  if (panel.hidden || panel.classList.contains("fechando")) return;
  app.painelRequest = (app.painelRequest || 0) + 1;
  panel.setAttribute("aria-busy", "false");
  panel.classList.remove("aberto");
  panel.classList.add("fechando");
  document.getElementById("painel-borda")?.remove();
  app.cardLargura = undefined;
  markOpened();
  const duration = matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 180;
  app.painelFechando = setTimeout(() => {
    panel.hidden = true; panel.classList.remove("fechando");
    warnNewReminders();
    if (app.rascunhoDigitado) { app.rascunhoDigitado = false; render(); }  // só agora: refazer a tela antes perderia o clique em Salvar
  }, duration);
  if (restoreFocus !== false) {
    const { foco, focus } = app.painelOrigem?.dataset || {};  // a lista refeita enquanto o card estava aberto tem o mesmo botão, em outro nó
    const again = foco ? `[data-foco="${CSS.escape(foco)}"]` : focus ? `[data-focus="${CSS.escape(focus)}"]` : "";
    const target = app.painelOrigem?.isConnected ? app.painelOrigem : again && document.querySelector(again) || document.getElementById("conteudo");
    target.focus({ preventScroll: true });
  }
}

// Lugar e largura do card (@1189) --------------------------------------------------
// O card abre do lado oposto ao painel de onde veio o clique; vindo de fora dos painéis, oposto ao de Agentes. A posição
// deles é lida na hora (`.pn`, de paineis.js). Sem CARD_MIN de espaço livre, o card cobre a borda do painel; nunca o empurra.
const CARD_MIN = 380, CARD_MAX = 1200;
const CARD_WIDTH = { card: 940, folha: 500 };  // `folha`: os detalhes de um agente, o uso e os recados (`teamPanel`)
const usualWidth = () => CARD_WIDTH[document.getElementById("painel").dataset.tipo];

// A largura que a pessoa escolheu neste navegador, uma para o card e outra para a folha, ou null.
const widthPref = () => document.getElementById("painel").dataset.tipo + ".largura";
function chosenCardWidth() {
  const width = Number(pref(widthPref(), ""));
  return width >= CARD_MIN && width <= CARD_MAX ? width : null;
}

// { lado, inicio, fim } do espaço do card. Sem painel à vista, o lado direito inteiro.
function panelSpace() {
  const total = document.documentElement.clientWidth;
  const boards = [...document.querySelectorAll(".pn:not([hidden])")];
  if (!boards.length) return { lado: "dir", inicio: 0, fim: total, sozinho: true };
  const nav = document.querySelector(".navegacao")?.offsetWidth || 0, left = nav < total / 2 ? nav : 0;
  const placed = boards.map((node) => {
    const { left: inicio, right: fim } = node.getBoundingClientRect(), { onde, lado } = node.dataset;
    // O solto conta pelo lado em que está a maior parte dele: o card fica com o de mais espaço.
    return { id: node.id, inicio, fim, lado: onde !== "livre" && lado ? lado : inicio + fim < left + total ? "esq" : "dir" };
  });
  const same = placed.every((item) => item.lado === placed[0].lado) ? placed[0] : null;
  const from = placed.find((item) => item.id === app.painelDe) || placed.find((item) => item.id === "pn-agentes") || same;
  const lado = from?.lado === "dir" ? "esq" : "dir";
  // Vai da beira da janela até os painéis do outro lado. Um painel que já esteja no lado do card fica embaixo dele.
  const across = placed.filter((item) => item.lado !== lado);
  if (lado === "dir") return { lado, inicio: Math.max(0, Math.min(total - CARD_MIN, Math.max(left, ...across.map((item) => item.fim)))), fim: total };
  const start = Math.max(0, Math.min(left, total - CARD_MIN));
  return { lado, inicio: start, fim: Math.min(total, Math.max(start + CARD_MIN, Math.min(total, ...across.map((item) => item.inicio)))) };
}

// Só estilo: o conteúdo, a rolagem e o foco ficam como estavam quando um painel muda com o card aberto.
function placePanel() {
  const panel = document.getElementById("painel");
  if (panel.hidden || panel.classList.contains("fechando") && !app.abrindoPainel) return;
  let handle = document.getElementById("painel-borda");
  if (NARROW()) {  // no celular o card ocupa a tela toda
    handle?.remove();
    delete panel.dataset.lado;
    for (const name of ["left", "right", "width", "max-width", "--painel-fora"]) panel.style.removeProperty(name);
    return;
  }
  const { lado, inicio, fim, sozinho } = panelSpace(), room = Math.floor(fim - inicio), card = panel.dataset.tipo in CARD_WIDTH;
  const width = Math.min(app.cardLargura === undefined ? chosenCardWidth() ?? usualWidth() : app.cardLargura ?? usualWidth(), room);
  panel.dataset.lado = lado;
  Object.assign(panel.style, { left: lado === "esq" ? inicio + "px" : "auto", right: lado === "dir" ? document.documentElement.clientWidth - fim + "px" : "auto",
    width: card ? width + "px" : "", maxWidth: room + "px" });
  // Encostado na janela, entra por fora dela; entre a navegação e um painel, só desliza um pouco, sem passar por cima.
  panel.style.setProperty("--painel-fora", sozinho ? "100%" : lado === "esq" ? "-24px" : "24px");
  if (!card) return handle?.remove();
  if (!handle) {
    handle = cardHandle();
    panel.after(handle);
  }
  handle.style.left = (lado === "esq" ? inicio + width : fim - width) + "px";
  for (const [name, value] of [["now", width], ["min", Math.min(CARD_MIN, room)], ["max", Math.min(CARD_MAX, room)]]) handle.setAttribute("aria-value" + name, Math.round(value));
}

// A borda do lado solto, como a dos painéis: arrastar, setas (Shift anda mais) e duplo clique para o padrão.
function cardHandle() {
  const handle = h("div", { id: "painel-borda", class: "painel-borda", role: "separator", tabindex: "0", "aria-orientation": "vertical", "aria-controls": "painel",
    "aria-label": "Largura do painel aberto: use as setas", title: "Arraste para mudar a largura. Duplo clique volta ao padrão." });
  const shown = () => document.getElementById("painel").offsetWidth;
  const sign = () => (document.getElementById("painel").dataset.lado === "esq" ? 1 : -1);
  // Encostar no limite da janela não é escolher uma largura menor: vale a que a pessoa já tinha.
  const wanted = (asked, before) => {
    const { inicio, fim } = panelSpace(), width = Math.round(Math.max(CARD_MIN, Math.min(CARD_MAX, asked)));
    return width >= Math.floor(fim - inicio) && (before ?? usualWidth()) >= width ? before : width;
  };
  const save = () => {
    if (app.cardLargura !== undefined) setPref(widthPref(), app.cardLargura ?? "");
    app.cardLargura = undefined;
    placePanel();
  };
  handle.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const start = shown(), before = chosenCardWidth(), x = event.clientX;
    const move = (now) => {
      if (now.clientX === x && app.cardLargura === undefined) return;
      app.cardLargura = wanted(start + (now.clientX - x) * sign(), before);
      placePanel();
    };
    const drop = () => {
      stop();
      save();
    };
    const stop = () => {
      handle.classList.remove("ativa");
      window.removeEventListener("keydown", quit, true);
      for (const [name, action] of [["pointermove", move], ["pointerup", drop], ["pointercancel", drop]]) handle.removeEventListener(name, action);
    };
    // Esc no meio do arraste desiste dele: nada é guardado e o card continua aberto.
    const quit = (now) => {
      if (!handle.isConnected) return stop();
      if (now.key !== "Escape") return;
      now.preventDefault();
      now.stopPropagation();
      stop();
      app.cardLargura = undefined;
      placePanel();
    };
    window.addEventListener("keydown", quit, true);
    try { handle.setPointerCapture(event.pointerId); } catch (error) { /* sem captura: segue pela borda */ }
    handle.classList.add("ativa");
    for (const [name, action] of [["pointermove", move], ["pointerup", drop], ["pointercancel", drop]]) handle.addEventListener(name, action);
  });
  handle.addEventListener("keydown", (event) => {
    const way = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!way) return;
    event.preventDefault();
    app.cardLargura = wanted(shown() + way * sign() * (event.shiftKey ? 80 : 16), chosenCardWidth());
    save();
  });
  handle.addEventListener("dblclick", () => { app.cardLargura = null; save(); });
  return handle;
}

const sheetOpen = () => { const panel = document.getElementById("painel"); return !panel.hidden && !panel.classList.contains("fechando"); };
function sheetCovers(node) {
  const sheet = document.getElementById("painel").getBoundingClientRect(), box = node.getBoundingClientRect();
  return sheetOpen() && box.left < sheet.right && box.right > sheet.left && box.top < sheet.bottom && box.bottom > sheet.top;
}
const cardOpen = (id) => app.folha === "card:" + id && sheetOpen();

// O formulário do card guarda o que se digita no rascunho. A anotação, o link, o anexo ou o motivo de arquivar ainda não
// aplicado se perderia: conta o campo em que a pessoa mexeu, que não está vazio nem voltou ao que era.
const UNAPPLIED = "#painel :is(.material-form, .material-editar form) :is(input, textarea, select)";
const typed = new WeakSet(), valueBefore = new WeakMap();
document.addEventListener("focusin", ({ target }) => { if (target.matches?.(UNAPPLIED) && !valueBefore.has(target)) valueBefore.set(target, target.value); });
document.addEventListener("input", ({ target }) => { if (target.matches?.(UNAPPLIED)) typed.add(target); });
function unapplied() {
  return Boolean(app.folha?.startsWith("card:")) && sheetOpen() && [...document.querySelectorAll(UNAPPLIED)].some((field) => typed.has(field)
    && field.value.trim() && field.value !== (valueBefore.get(field) ?? field.defaultValue ?? ""));
}

// Antes de trocar ou fechar o card a pedido da pessoa; `false` quando ela prefere ficar.
function leaveCard() {
  if (!unapplied()) return true;
  if (window.confirm("Descartar o texto não aplicado deste card?")) return true;
  app.abrindoPainel = true;  // este clique não é um clique fora
  setTimeout(() => { app.abrindoPainel = false; }, 0);
  return false;
}
function leavePanel(restoreFocus) {
  if (leaveCard()) closePanel(restoreFocus);
}

// De onde saiu o último clique ou tecla: diz de que painel o card foi aberto.
for (const name of ["click", "keydown"]) document.addEventListener(name, (event) => {
  app.gesto = event.target;
  app.gestoVezes = event.detail || 0;
  if (app.gestoVezes < 2) app.folhaFechada = null;
}, true);

// O mesmo card ou nome, clicado de novo, fecha. O segundo clique de um clique duplo não o abre outra vez.
function closeSame() {
  app.folhaFechada = app.folha;
  closePanel();
}
window.addEventListener("mesa:mudou", () => { placePanel(); markOpened(); });

// Marca na lista de Agentes o coordenador ou o card aberto ao lado. A lista se refaz sozinha: enquanto há folha, a marca volta.
const MARKED = '[data-a="detalhe"], .ap-co > button, .ap-parado, .ap-espera > button';
let listWatch;
function markOpened() {
  const panel = document.getElementById("painel"), list = document.getElementById("pn-agentes");
  if (!list) return;
  listWatch ||= new MutationObserver(() => markOpened());
  listWatch.disconnect();
  const open = !panel.hidden && !panel.classList.contains("fechando"), card = panel.dataset.tipo === "card";
  const key = !open ? null : card ? app.folha.slice("card:".length) : panel.dataset.tipo === "folha" ? app.folhaDe : null;
  for (const node of list.querySelectorAll("[data-k]")) {
    const on = Boolean(key) && node.dataset.k === key && node.matches(card ? '[data-a="card"]' : MARKED);
    if (on) node.setAttribute("aria-current", "true"); else node.removeAttribute("aria-current");
  }
  if (open) listWatch.observe(list, { childList: true, subtree: true, attributes: true, attributeFilter: ["aria-current", "data-k"] });
}
window.addEventListener("resize", placePanel);

// Visões ------------------------------------------------------------------------
// Cada visão: { titulo, render(estado) -> Node | Promise<Node> }.
const CLOSED = ["concluido", "arquivado"];
const ROLE_ORDER = ["ativo", "validacao", "pronto", "entrada", "concluido", "arquivado"];

function pref(key, fallback) {
  try { return localStorage.getItem("yabook." + key) ?? fallback; } catch (error) { return fallback; }
}
function setPref(key, value) {
  try { localStorage.setItem("yabook." + key, value); } catch (error) { /* armazenamento indisponível */ }
}

function work(estado) {
  return estado.tarefas.filter((t) => t.tipo !== "pergunta");
}

// Consolida só os itens presentes na visão, preservando o filho quando o pai
// estiver fechado ou fora do filtro. Sem prazo intermediário, compara com o
// ancestral mais próximo que tenha data; datas diferentes continuam separadas.
function deadlineTasks(tasks) {
  const index = new Map(tasks.map((task) => [task.id, task]));
  return tasks.filter((task) => {
    if (!task.prazo || CLOSED.includes(task.papel)) return false;
    const seen = new Set([task.id]);
    let parent = index.get(task.pai);
    while (parent && !seen.has(parent.id)) {
      if (CLOSED.includes(parent.papel)) return true;
      if (parent.prazo) return parent.prazo !== task.prazo;
      seen.add(parent.id);
      parent = index.get(parent.pai);
    }
    return true;
  }).sort((a, b) => a.prazo.localeCompare(b.prazo));
}

function byOrder(a, b) {
  return (a.ordem || 0) - (b.ordem || 0) || a.titulo.localeCompare(b.titulo);
}

function byRecent(a, b) {
  return ((changeStamp(b) ?? -Infinity) - (changeStamp(a) ?? -Infinity)) || byOrder(a, b);
}

// Mesma ordem de `priority_key` (commands.py): prioridade e última alteração; sem prioridade vai para o fim.
function byPriority(a, b) {
  return (effectivePriority(a) || 9) - (effectivePriority(b) || 9) || byRecent(a, b);
}

const BOARD_ORDERS = [["recentes", "Ordenar: última alteração"], ["prioridade", "Ordenar: prioridade"], ["manual", "Ordenar: manual"]];

function boardOrder(a, b) {
  const order = pref("quadro.ordem", "recentes");
  if (order === "manual") return byOrder(a, b);
  const closed = CLOSED.includes(a.papel) && CLOSED.includes(b.papel);
  return order === "prioridade" && !closed ? byPriority(a, b) : byRecent(a, b);
}

function epicAncestors(task, map) {
  const ids = [], seen = new Set();
  for (let current = task; current && !seen.has(current.id); current = map[current.pai]) {
    seen.add(current.id);
    if (current.nivel === "epico") ids.push(current.id);
  }
  return ids;
}

function epicOf(task, map) {
  return epicAncestors(task, map)[0] || null;
}

// Estimativa × tempo registrado: horas registradas das tarefas concluídas por size, para calibrar a escala.
async function estimateSection() {
  let data;
  try { data = await api("/api/estimativa"); } catch (e) { data = null; }
  if (!data || !Array.isArray(data.por_size)) return null;  // a Ficha segue mesmo sem a comparação
  const updateRule = async (rule, acao) => {
    try {
      const response = await sendWrite("/api/calibracao/regra", { method: "POST",
        headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN },
        body: JSON.stringify({ acao, escopo: rule.escopo, fatores: rule.fatores }) });
      if (!response.ok) throw new Error((await response.json()).error);
      await refresh();
    } catch (error) {
      alert(error.message);
    }
  };
  const observation = data.observacao || {};
  const range = (f) => f[1] === null ? `mais de ${hours(f[0])}` : `até ${hours(f[1])}`;
  return h("section", { class: "estimativa" },
    h("h2", {}, "Estimativa × tempo registrado"),
    h("p", { class: "vazio" }, `${data.tarefas} concluídas com Size e horas. ${data.sem_size || 0} sem Size. Esforço = captura repartida + horas informadas.`),
    h("p", { class: "vazio" }, observation.comparadas
      ? `Sugestões comparadas: ${observation.comparadas} · Melhoraram: ${observation.melhorou || 0} · Pioraram: ${observation.piorou || 0} · Empataram: ${observation.empatou || 0}`
      : "Aguardando entregas com sugestão registrada e cobertura confirmada."),
    h("table", {}, h("thead", {}, h("tr", {}, ["Size", "Faixa esperada", "Com horas", "Sem horas", "Excluídas", "Na faixa", "Abaixo", "Acima", "Mediana"].map((c, i) => h("th", { class: i > 1 ? "num" : null }, c)))),
      h("tbody", {}, data.por_size.map((g) => h("tr", {},
        h("td", {}, sizeNumber(g)), h("td", {}, range(g.faixa)),
        ...[g.quantidade, g.sem_horas, g.excluidas, g.dentro, g.abaixo, g.acima].map((value) => h("td", { class: "num" }, String(value ?? 0))),
        h("td", { class: "num" }, g.mediana === null ? "—" : hours(g.mediana)))))),
    (data.regras || []).length ? [h("h3", {}, "Regras por projeto"), ...data.regras.map((rule) => {
      const current = [...rule.historico].reverse().find((e) => Object.hasOwn(e, "size"));
      const delegated = [...rule.historico].reverse().find((e) => Object.hasOwn(e, "delegada"))?.delegada;
      return h("div", {},
        h("p", {}, `${rule.escopo} · ${rule.fatores.join(", ")} · ${current?.size ? `Size ${current.size}` : delegated ? "Aprendizado delegado" : "Em observação"}`),
        current?.motivo ? h("p", { class: "sub" }, current.motivo) : null,
        TOKEN && (current?.size || delegated) ? h("button", { class: "botao", type: "button", onclick: () => updateRule(rule, "desativar") }, "Desativar") : null,
        TOKEN && rule.historico.filter((e) => Object.hasOwn(e, "size")).length >= 2
          ? h("button", { class: "botao", type: "button", onclick: () => updateRule(rule, "reverter") }, "Restaurar regra anterior") : null);
    })] : null,
    ...(data.amostra || []).filter((row) => row.estimativa?.sugerido).map((row) =>
      h("p", {}, h("button", { class: "link", type: "button", onclick: () => openTask(row.id) },
        (row.numero ? `@${row.numero} ` : "") + row.titulo),
      ` · Size inicial ${row.size} · Sugestão ${row.estimativa.sugerido} · Faixa pelas horas ${row.size_pelas_horas}`,
      row.comparavel ? "" : " · Fora do aprendizado")),
    data.fora_da_faixa.length ? [h("h3", {}, "Fora da faixa"),
      h("table", {}, h("tbody", {}, data.fora_da_faixa.map((r) => h("tr", {},
        h("td", {}, h("button", { class: "link", type: "button", onclick: () => openTask(r.id) }, (r.numero ? `@${r.numero} ` : "") + r.titulo)),
        h("td", {}, sizeNumber(r)), h("td", { class: "num" }, hours(r.horas)),
        h("td", {}, "pelas horas: ", sizeNumber({ size: r.size_pelas_horas }))))))]
      : h("p", { class: "vazio" }, "Nenhuma tarefa fora da faixa."));
}

// Colunas fechadas mostram só as 5 mais recentes até a pessoa pedir todas; a busca mostra tudo.
const CLOSED_PREVIEW = 5;
// Data do evento de conclusão; editar um card concluído não a altera.
function doneStamp(task) {
  return task.concluida_em || task.atualizada || "";
}

function statusAge(task) {
  const since = Date.parse(task.coluna_desde || "");
  return Number.isFinite(since) ? Math.max(0, Math.floor((Date.now() - since) / 86400000)) : 0;
}

function closedPreview(column, cards) {
  if (!["concluido", "arquivado"].includes(column.papel) || (app.busca || "").trim() || (app.colunasAbertas || {})[column.id]
      || cards.length <= CLOSED_PREVIEW) return cards;
  const recent = new Set([...cards].sort((a, b) => String(doneStamp(b)).localeCompare(String(doneStamp(a))))
    .slice(0, CLOSED_PREVIEW).map((t) => t.id));
  return cards.filter((t) => recent.has(t.id));
}

// Espera (#966): o card com Aguardando que ainda não começou aparece no grupo do fim do Backlog, mesmo estando em Pronto.
// Só a apresentação muda: sem a marcação, ele volta sozinho para a coluna em que está gravado.
function inWaitingGroup(task, columns) {
  return !!task.aguardando && columns.some((c) => c.papel === "entrada")
    && ["entrada", "pronto"].includes(columns.find((c) => c.id === task.coluna)?.papel);
}

function waitingHome(task, columns) {
  const own = columns.find((c) => c.id === task.coluna);
  return own.papel === "entrada" ? own.id : columns.find((c) => c.papel === "entrada").id;
}

function waitingGroup(columnId, cards) {
  if (!cards.length) return null;
  // Na busca e em "Só aguardando" a pessoa já pediu esses cards: o grupo não os esconde.
  const forced = !!(app.busca || "").trim() || pref("quadro.aguardando", "0") === "1";
  const open = forced || !!app.esperaAberta?.[columnId];
  const days = (task) => waitingDays(task) ? ` · ${waitingDays(task)}d` : "";
  return h("section", { class: "grupo-espera", "aria-label": "Em espera" },
    h("button", { class: "grupo-espera-titulo", type: "button", "aria-expanded": String(open), disabled: forced,
      onclick: () => { app.esperaAberta = { ...(app.esperaAberta || {}), [columnId]: !open }; render(); } },
      h("span", { class: "grupo-espera-seta", "aria-hidden": "true" }, open ? "▾" : "▸"),
      h("span", { class: "nome" }, "Em espera"), h("span", { class: "contador" }, String(cards.length))),
    open ? cards.map((task) => h("div", { class: "espera-item" },
      h("p", { class: "espera-motivo" }, `Aguardando: ${task.aguardando}${days(task)}`), card(task, { enxuto: true }))) : null);
}

// Cards da coluna na ordem mostrada, sem os do grupo de espera, que tem ordem própria.
function columnCardNodes(column, exceptId) {
  return [...column.querySelectorAll(".card")].filter((n) => n.dataset.id !== exceptId && !n.closest(".grupo-espera"));
}

function boardMachines(estado) {
  return [...new Set(work(estado).map((task) => task.maquina).filter(Boolean))].sort();
}

function boardMachineFilter(machines) {
  const selected = pref("quadro.maquina", "");
  return machines.includes(selected) ? selected : "";
}

const BOARD_FILTER_DEFAULTS = {
  maquina: "", epico: "", nivel: "", repositorio: "", pai: "", arquivadas: "0", chamados: "0", aguardando: "0", prioridade: "", assunto: "", tipoTrabalho: "", plano: "", fila: "",
  ocultas: "[]", repositoriosOcultos: "[]",
};

// Contexto do quadro: Trabalho, Pessoal ou Tudo, pela classificação pessoal de cada tarefa.
// Fica fora dos filtros: Limpar filtros não o altera.
const BOARD_CONTEXTS = [["trabalho", "Trabalho"], ["pessoal", "Pessoal"], ["", "Tudo"]];

function boardContext() {
  const value = pref("quadro.contexto", "");
  return BOARD_CONTEXTS.some(([key]) => key === value) ? value : "";
}

function inBoardContext(task, context) {
  return !context || (context === "pessoal") === Boolean(task.pessoal);
}

// Filtros salvos: combinações nomeadas de filtros, contexto e busca, versionadas na base (`filtros/`).
// Os gravados antes no navegador (`quadro.salvos`) seguem visíveis até a importação para a base.
function localBoardFilters() {
  try {
    const value = JSON.parse(pref("quadro.salvos", "[]"));
    return Array.isArray(value) ? value.filter((item) => item && typeof item.nome === "string" && item.nome.trim()) : [];
  } catch {
    return [];
  }
}

const filterKey = (nome) => nome.trim().toLocaleLowerCase("pt-BR");

function savedBoardFilters() {
  const base = Array.isArray(app.estado?.filtros_salvos) ? app.estado.filtros_salvos : [];
  const names = new Set(base.map((item) => filterKey(item.nome)));
  return [...base, ...localBoardFilters().filter((item) => !names.has(filterKey(item.nome)))];
}

async function postBoardFilters(body) {
  if (SNAPSHOT) throw new Error("Indisponível na cópia estática");
  const response = await sendWrite("/api/filtros", { method: "POST",
    headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN }, body: JSON.stringify(body) });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || response.statusText);
  if (app.estado) app.estado.filtros_salvos = result.filtros;
  return result;
}

// Leva uma vez os filtros do navegador para a base; em falha, eles ficam e a próxima leitura tenta de novo.
async function importLocalBoardFilters() {
  const local = localBoardFilters();
  if (SNAPSHOT || !local.length || app.importandoFiltros) return;
  app.importandoFiltros = true;
  try {
    await postBoardFilters({ acao: "importar", filtros: local });
    try { localStorage.removeItem("yabook.quadro.salvos"); } catch (error) { /* armazenamento indisponível */ }
    render();
  } catch (error) {
    /* base indisponível: segue com a cópia do navegador */
  } finally {
    app.importandoFiltros = false;
  }
}

function currentBoardFilter() {
  const filtros = Object.fromEntries(Object.keys(BOARD_FILTER_DEFAULTS).map((name) =>
    [name, pref("quadro." + name, BOARD_FILTER_DEFAULTS[name])]));
  return { filtros, contexto: boardContext(), busca: (app.busca || "").trim() };
}

function sameBoardFilter(saved, current) {
  return (saved.contexto || "") === current.contexto && (saved.busca || "") === current.busca &&
    Object.keys(BOARD_FILTER_DEFAULTS).every((name) =>
      (saved.filtros?.[name] ?? BOARD_FILTER_DEFAULTS[name]) === current.filtros[name]);
}

// Grava na base; com ela indisponível, avisa e não guarda nada só no navegador.
async function saveBoardFilter(name) {
  const nome = String(name || "").trim().slice(0, 40);
  if (!nome) return false;
  try {
    await postBoardFilters({ acao: "salvar", filtro: { nome, ...currentBoardFilter() } });
  } catch (error) {
    announce(`Filtro ${nome} não foi gravado: ${error.message}`);
    return false;
  }
  announce(`Filtro ${nome} salvo.`);
  return true;
}

// Clique no atalho ativo desfaz o filtro: volta ao estado anterior à aplicação ou, sem ele, aos padrões.
function toggleSavedBoardFilter(saved) {
  const current = currentBoardFilter();
  if (sameBoardFilter(saved, current)) {
    const previous = app.filtroSalvoAnterior?.nome === saved.nome ? app.filtroSalvoAnterior.estado : null;
    app.filtroSalvoAnterior = null;
    applySavedBoardFilter(previous && !sameBoardFilter(saved, previous) ? previous
      : { filtros: {}, contexto: current.contexto, busca: "" });
    return;
  }
  app.filtroSalvoAnterior = { nome: saved.nome, estado: current };
  applySavedBoardFilter(saved);
}

function applySavedBoardFilter(saved) {
  for (const [name, value] of Object.entries(BOARD_FILTER_DEFAULTS)) {
    const chosen = saved.filtros?.[name];
    setPref("quadro." + name, typeof chosen === "string" ? chosen : value);
  }
  setPref("quadro.contexto", BOARD_CONTEXTS.some(([key]) => key === saved.contexto) ? saved.contexto : "");
  searchBoard(saved.busca || "");
}

async function removeSavedBoardFilter(nome) {
  const local = localBoardFilters(), remaining = local.filter((item) => filterKey(item.nome) !== filterKey(nome));
  if (remaining.length !== local.length) setPref("quadro.salvos", JSON.stringify(remaining));
  if ((app.estado?.filtros_salvos || []).some((item) => filterKey(item.nome) === filterKey(nome))) {
    try {
      await postBoardFilters({ acao: "excluir", nome });
    } catch (error) {
      announce(`Filtro ${nome} não foi excluído: ${error.message}`);
    }
  }
  render();
}

// Filtros diferentes do padrão, sempre visíveis como chips; o X restaura só aquele filtro.
function activeBoardFilters(estado) {
  const value = (name) => pref("quadro." + name, BOARD_FILTER_DEFAULTS[name]);
  const tasks = work(estado), byId = new Map(tasks.map((task) => [task.id, task]));
  const named = (id) => {
    const task = byId.get(id) || estado.epicos?.find((epic) => epic.id === id);
    return task ? [task.numero ? `@${task.numero}` : "", task.titulo].filter(Boolean).join(" ") : id;
  };
  const reset = (name) => () => applyBoardFilter(name, BOARD_FILTER_DEFAULTS[name]);
  const chips = [];
  const add = (label, remove) => chips.push({ label, remove });
  const plan = selectedPlan(estado);
  if (plan) add(`Frente: ${planName(plan)}`, reset("plano"));
  const machine = boardMachineFilter(boardMachines(estado));
  if (machine) add(`Máquina: ${machine}`, reset("maquina"));
  if (value("epico")) add(value("epico") === "-" ? "Sem épico" : `Épico: ${named(value("epico"))}`, reset("epico"));
  if (value("repositorio")) add(`Repositório: ${value("repositorio")}`, reset("repositorio"));
  if (value("pai")) add(`Pai: ${named(value("pai"))}`, reset("pai"));
  const levels = { epico: "Épicos", historia: "Histórias", tarefa: "Tarefas", "-": "Sem nível" };
  if (value("nivel")) add(`Nível: ${levels[value("nivel")] || value("nivel")}`, reset("nivel"));
  if (value("prioridade")) add(value("prioridade") === "-" ? "Sem prioridade" : `Prioridade: P${value("prioridade")}`, reset("prioridade"));
  if (value("assunto")) add(value("assunto") === "-" ? "Sem assunto"
    : `Assunto: ${(estado.assuntos || []).find((item) => item.id === value("assunto"))?.nome || value("assunto")}`, reset("assunto"));
  if (value("tipoTrabalho")) add(value("tipoTrabalho") === "-" ? "Sem tipo"
    : `Tipo: ${workTypeName(value("tipoTrabalho")) || value("tipoTrabalho")}`, reset("tipoTrabalho"));
  if (value("fila")) add(`Fila: ${value("fila") === "*" ? "qualquer situação" : QUEUE_STATES[value("fila")]?.[0] || value("fila")}`
    + (["desligado", "sem sinal"].includes(app.fila?.data?.programa) ? ` (programa ${app.fila.data.programa})` : ""), reset("fila"));
  if (value("arquivadas") === "1") add("Com arquivadas", reset("arquivadas"));
  const modes = { 1: "Só", ocultar: "Sem" };
  if (modes[value("chamados")]) add(`${modes[value("chamados")]} chamados`, reset("chamados"));
  if (modes[value("aguardando")]) add(`${modes[value("aguardando")]} aguardando`, reset("aguardando"));
  const hidden = hiddenBoardValues("ocultas").size, hiddenRepos = hiddenBoardValues("repositoriosOcultos").size;
  if (hidden) add(`${hidden} card${hidden > 1 ? "s" : ""} oculto${hidden > 1 ? "s" : ""}`, reset("ocultas"));
  if (hiddenRepos) add(`${hiddenRepos} repositório${hiddenRepos > 1 ? "s" : ""} oculto${hiddenRepos > 1 ? "s" : ""}`, reset("repositoriosOcultos"));
  const query = (app.busca || "").trim();
  if (query) add(`Busca: ${query}`, () => searchBoard(""));
  return chips;
}

function activeFilterChips(estado) {
  return activeBoardFilters(estado).map(({ label, remove }) => h("span", { class: "filtro-ativo-chip", title: label },
    h("span", { class: "filtro-ativo-rotulo", onclick: remove }, label),
    h("button", { type: "button", class: "filtro-ativo-remover", title: `Remover ${label}`, "aria-label": `Remover filtro ${label}`,
      onclick: remove }, "×")));
}

// Planos das frentes (#964): a ordem vem de `frentes/`, e a etapa, do próprio card.
const plansByState = new WeakMap();  // cada card consulta o plano; o cálculo é um por estado

function boardPlans(estado) {
  if (!estado?.frentes?.length) return [];
  if (!plansByState.has(estado)) plansByState.set(estado, readPlans(estado));
  return plansByState.get(estado);
}

function readPlans(estado) {
  const index = taskIndex(estado.tarefas);
  return estado.frentes.map((front) => {
    const itens = front.cards.map((entry) => ({ ...entry, tarefa: index.get(entry.id) }))
      .filter((entry) => entry.tarefa && entry.tarefa.papel !== "arquivado")
      .map((entry, position) => ({ ...entry, posicao: position + 1, feito: entry.tarefa.papel === "concluido" }));
    return { ...front, itens, feitos: itens.filter((item) => item.feito).length,
      espera: itens.filter((item) => item.espera && !item.feito).length };
  }).filter((plan) => plan.itens.length || plan.rotulo || plan.titulo);  // plano com nome aparece mesmo vazio
}

// Frente com um plano só aparece pelo coordenador; com vários, cada um pelo identificador (#901).
function planTag(plan) {
  if (!plan.rotulo) return frontTag(plan);
  return h("span", { class: "frente-tag", "data-papel": plan.papel, ...frontColor(plan) }, h("b", {}, plan.rotulo));
}

function planName(plan) {
  const name = plan.rotulo || frontName(plan);
  return plan.titulo ? `${name}: ${plan.titulo}` : name;
}

function selectedPlan(estado) {
  const id = pref("quadro.plano", "");
  return id ? boardPlans(estado).find((plan) => plan.id === id) || null : null;
}

function planBadges(task) {
  return boardPlans(effectiveState()).flatMap((plan) => {
    const item = plan.itens.find((entry) => entry.id === task.id);
    if (!item) return [];
    const title = `Plano ${planName(plan)}`;
    return [h("span", { class: "card-plano", role: "img", title, "aria-label": title }, planTag(plan))];
  });
}

// Painel "Planos" (#1021): um cartão por frente, com o que ela faz agora e os três próximos cards, em ordem.
function filterByPlan(id) {
  applyBoardFilter("plano", pref("quadro.plano", "") === id ? "" : id);
  closePanel(false);
}

function planRow({ tarefa, espera, feito }) {
  return h("li", {}, h("button", { type: "button", class: "frente-card", "data-focus": `plano-card:${tarefa.id}`, onclick: () => openTask(tarefa.id) },
    tarefa.numero ? h("b", {}, `@${tarefa.numero}`) : null,
    h("span", {}, tarefa.titulo, espera && !feito ? h("em", {}, "Espera você") : null)));
}

function planQueue(plan) {
  const open = plan.itens.filter((item) => !item.feito), doing = open.filter((item) => item.tarefa.papel === "ativo");
  const next = open.filter((item) => !doing.includes(item)).slice(0, 3), done = plan.itens.filter((item) => item.feito);
  const list = (title, items) => items.length ? [h("h4", {}, title), h("ol", {}, items.map(planRow))] : null;
  return [list("Fazendo", doing), list("Próximos", next), open.length ? null : h("p", { class: "vazio" }, "Nada na fila."),
    done.length ? h("details", { "data-plano": plan.id }, h("summary", {}, "Concluídos"), h("ol", {}, done.map(planRow))) : null];
}

function planStatus(plan) {
  if (plan.situacao === "planejando") return "Planejando";
  if (plan.situacao === "pausado") return "Pausado";
  if (!plan.itens.length) return "Sem tarefas";
  return plan.feitos === plan.itens.length ? "Concluído" : "Em andamento";
}

// Plano com nome: título, frase e situação; o clique abre as tarefas dele, em ordem, e filtra o quadro (#1021).
function namedPlan(plan) {
  const chosen = (app.planoAberto || pref("quadro.plano", "")) === plan.id;
  const open = plan.itens.filter((item) => !item.feito), done = plan.itens.filter((item) => item.feito);
  return h("div", { class: "frente-item" },
    h("button", { type: "button", class: "plano-item", "data-focus": `plano:${plan.id}`, "aria-expanded": String(chosen),
      onclick: () => { app.planoAberto = null; applyBoardFilter("plano", chosen ? "" : plan.id); fillPlansPanel(); } },
      h("strong", {}, plan.titulo || `Plano ${plan.rotulo}`),
      plan.descricao ? h("span", {}, plan.descricao) : null,
      h("small", {}, [planStatus(plan), plan.rotulo].filter(Boolean).join(" · "))),
    chosen ? [open.length ? h("ol", {}, open.map(planRow)) : h("p", { class: "vazio" }, plan.itens.length ? "Nada na fila." : "Nenhuma tarefa ainda."),
      done.length ? h("details", { "data-plano": plan.id }, h("summary", {}, "Concluídos"), h("ol", {}, done.map(planRow))) : null] : null);
}

function frontPlans(plans) {
  const fronts = new Map();
  for (const plan of plans) fronts.set(plan.nome, [...(fronts.get(plan.nome) || []), plan]);
  return [...fronts.values()].map((list) => {
    if (list.some((plan) => plan.titulo)) {
      return h("section", { class: "frente-plano", ...frontColor(list[0]) }, h("h3", {}, frontTag(list[0])), list.map(namedPlan));
    }
    const single = list.length === 1 && !list[0].rotulo;
    const pick = (plan, content) => h("button", { type: "button", class: "frente-nome", "data-focus": `plano:${plan.id}`,
      "aria-pressed": String(pref("quadro.plano", "") === plan.id), title: `${planName(plan)}. Mostrar só os cards deste plano`,
      onclick: () => filterByPlan(plan.id) }, content);
    return h("section", { class: "frente-plano", ...frontColor(list[0]) },
      h("h3", {}, single ? pick(list[0], frontTag(list[0])) : frontTag(list[0])),
      list.map((plan) => [single ? null : pick(plan, planName(plan)), planQueue(plan)]));
  });
}

// Tela Mapa (#922): um cartão por frente, com o que ela espera da pessoa e o que faz. A espera e o trabalho são os da tela Agentes.
// `found` sem lista: a espera ainda não foi lida, e nenhuma frente é dada como parada.
function mapFronts(estado, found, team = []) {
  const hidden = new Set(estado.mapa_ocultos);  // o que é da empresa e a tela Agentes também não mostra neste PC
  const plans = boardPlans(estado).map((plan) => ({ ...plan, itens: plan.itens.filter((item) => !hidden.has(item.id)),
    ...(hidden.has(plan.id) ? { titulo: "", rotulo: "" } : {}) }));
  return (estado.mapa || []).map((front) => {
    const own = plans.filter((plan) => plan.nome === front.nome), items = own.flatMap((plan) => plan.itens);
    const open = items.filter((item) => !item.feito), doing = open.filter((item) => item.tarefa.papel === "ativo");
    const paused = new Set(own.filter((plan) => front.pausada || plan.situacao === "pausado").flatMap((plan) => plan.itens.map((item) => item.id)));
    const waits = (found || []).filter((item) => item.frente === front.nome && clearWait(item));
    // sem card em andamento, vale o que a tela Agentes mostra de quem está trabalhando
    const crew = team.find((item) => item.frente === front.nome);
    const work = !doing.length && crew && [crew.agente, ...crew.desenvolvedores].some((person) => person?.turno) ? teamDoing(crew) || "" : "";
    return { front, plans: own.filter((plan) => plan.titulo || plan.rotulo), waits, work, doing: doing.slice(0, 2),
      next: open.filter((item) => !doing.includes(item) && !paused.has(item.id)).slice(0, 3),
      done: items.filter((item) => item.feito).sort((a, b) => String(b.tarefa.atualizada).localeCompare(String(a.tarefa.atualizada))).slice(0, 5) };
  }).map((entry) => ({ ...entry, rank: entry.waits.length ? 0 : entry.doing.length || entry.work ? 1 : entry.next.length || !found ? 2 : 3 }))
    .sort((a, b) => a.rank - b.rank);
}

function mapWait([first, ...rest]) {
  const text = first.pergunta || first.texto, more = rest.length + (first.mais || 0);
  return h("div", { class: "mapa-espera" }, h("h4", {}, "Espera você"), h("p", { title: text }, text),
    first.link || more ? h("div", {}, first.link ? h("a", { class: "botao pequeno primario", "data-focus": "mapa-espera:" + first.chave, href: first.link }, "Abrir o chat") : null,
      more ? h("small", {}, `e mais ${more}`) : null) : null);
}

function mapCard({ front, plans, waits, work, doing, next, done }) {
  const face = { ...front, papel: "coordenador" };
  const part = (title, items, kind) => items.length ? h("div", { class: kind }, h("h4", {}, title), h("ol", {}, items.map(planRow))) : null;
  return h("li", { class: "caixa mapa-frente", ...frontCard(face) }, h("h3", {}, teamName_(front.nome, front.numero, face)),
    front.para_que ? h("p", { class: "mapa-para" }, front.para_que) : null,
    waits.length ? mapWait(waits) : null,
    work ? h("div", { class: "mapa-agora" }, h("h4", {}, "Agora"), h("p", {}, work)) : part("Agora", doing, "mapa-agora"),
    plans.length ? h("div", { class: "mapa-planos" }, h("h4", {}, "Planos"), h("ul", {}, plans.map((plan) => h("li", {},
      h("button", { type: "button", class: "plano-item", "data-focus": "mapa-plano:" + plan.id, onclick: () => openPlans(plan.id) },
        h("strong", {}, plan.titulo || plan.rotulo), h("small", {}, planStatus(plan))))))) : null,
    part("Em seguida", next, "mapa-seguir"),
    done.length ? h("details", { "data-plano": "mapa-" + front.id }, h("summary", {}, "Pronto"), h("ol", {}, done.map(planRow))) : null);
}

// Da tela Agentes, só os cartões e o que espera a pessoa; as conversas e as entregas não são pedidas.
function mapTeam() {
  const team = app.mapaEquipe = app.mapaEquipe || {};
  if (!SNAPSHOT && !(Date.now() - team.em < 15000)) {
    team.em = Date.now();
    mapRead("/api/tela-agentes", (data) => { team.dados = data; });
    mapRead("/api/tela-agentes/esperas", (data) => { team.esperas = data.esperas; team.falhou = data.falhou; team.lido = data.lido_em; },
      () => { team.falhou = true; });
  }
  return { crew: (team.dados || app.equipe?.dados)?.coordenadores || [], waits: team.esperas, falhou: team.falhou, lido: team.lido };
}

async function mapRead(path, keep, failed = () => {}) {
  const again = () => { if (currentView() === "mapa" && !document.hidden) mapRead(path, keep, failed); };
  let data;
  try {
    data = await chatRequest(path);
  } catch {
    failed();
    if (currentView() === "mapa") render();
    retryLater("mapa:" + path, true, again);
    return;
  }
  keep(data);
  if (currentView() === "mapa") render();
  retryLater("mapa:" + path, data.atualizando || data.falhou, again);
}

// O estado da leitura do que espera a pessoa, num canto fixo: sem ele, a tela pareceria dizer que nada espera.
function mapNote({ waits, falhou, lido }) {
  const [text, kind] = SNAPSHOT ? ["A cópia estática não mostra o que espera por você", "status"]
    : falhou ? [waits ? "Não foi possível atualizar" + (lido ? `. Na tela, o que foi lido ${when(lido)}` : "") : "Não deu para ler o que espera por você", "alert"]
      : waits ? [] : ["Lendo o que espera por você…", "status"];
  return text ? h("p", { class: "mapa-aviso" + (kind === "alert" ? " erro" : ""), role: kind }, text) : null;
}

function renderMap(estado) {
  // os agentes chegam por trás: a tela não espera por eles
  const read = mapTeam();
  const entries = mapFronts(estado, read.waits, read.crew);
  if (!entries.length) return emptyState("Nenhuma frente neste computador", "Quando uma frente for cadastrada, ela aparece aqui.");
  const grid = (list) => h("ul", { class: "mapa-grade" }, list.map(mapCard));
  const stopped = entries.filter((entry) => entry.rank === 3);
  clearTimeout(app.mapaTimer);  // a pergunta respondida some em até um minuto
  app.mapaTimer = setTimeout(() => { if (currentView() === "mapa" && !document.hidden) render(); }, 45000);
  return h("div", { class: "mapa" }, mapNote(read), grid(entries.filter((entry) => entry.rank < 3)),
    stopped.length ? h("section", { class: "mapa-paradas", "aria-label": "Paradas" }, h("h2", {}, "Paradas"), grid(stopped)) : null);
}

function fillPlansPanel() {
  const body = document.querySelector("#painel .planos-painel");
  if (!body) return;
  const open = new Set([...body.querySelectorAll("details[open]")].map((item) => item.getAttribute("data-plano")));
  fill(body, frontPlans(boardPlans(effectiveState())));
  for (const item of body.querySelectorAll("details")) item.open = open.has(item.getAttribute("data-plano"));
}

// `chosen`: o plano que já abre expandido, sem filtrar o quadro.
function openPlans(chosen) {
  if (!leaveCard()) return;
  app.planoAberto = typeof chosen === "string" ? chosen : null;
  app.painelLembretes = false;
  beginPanel();
  const panel = document.getElementById("painel");
  panel.setAttribute("aria-busy", "false");
  fill(panel, panelHeader("Planos"), h("div", { class: "painel-corpo planos-painel" }, frontPlans(boardPlans(effectiveState()))));
  focusPanel();
  if (app.planoAberto) panel.querySelector('.plano-item[aria-expanded="true"]')?.scrollIntoView({ block: "center" });
}

function fillPlans(estado, board) {
  const button = document.getElementById("abrir-planos");
  if (!button) return;
  button.hidden = !board || !boardPlans(estado).length;
  button.onclick = openPlans;
  fillPlansPanel();
}

const ANALYSIS_TABS = [["metricas", "Métricas"], ["revisoes", "Revisões"]];

function analysisTabsControl() {
  const current = pref("analises.aba", "metricas") === "revisoes" ? "revisoes" : "metricas";
  return ANALYSIS_TABS.map(([key, label]) => h("button", { type: "button", class: "contexto-opcao",
    "aria-pressed": String(key === current),
    onclick: () => { setPref("analises.aba", key); render(); } }, label));
}

const REVIEW_GRADES = { funciona: "ok", parcial: "atencao", "sem efeito": "alerta", "não funciona": "alerta", "sem dados": "neutro" };

// Aba Revisões: a última `plan retro`, como foi feita, as issues analisadas (com o card) e o histórico.
async function renderReviews() {
  let list;
  try {
    list = await api("/api/revisoes");
  } catch (error) {
    return emptyState("Revisões indisponíveis", error.message === "Indisponível na cópia estática"
      ? "As revisões aparecem só no painel local do Tasks." : error.message);
  }
  if (!list.revisoes.length) {
    return emptyState("Nenhuma revisão registrada", "O `do plan retro` grava cada revisão no Tasks com `task revisao gravar`.");
  }
  const names = list.revisoes.map((item) => item.nome);
  const chosen = names.includes(pref("analises.revisao", "")) ? pref("analises.revisao", "") : names[0];
  const review = await api("/api/revisao/" + encodeURIComponent(chosen));
  const meta = review.registro, coverage = meta.cobertura || {};
  const taskLink = (ref, task) => task
    ? h("button", { class: "link", type: "button", title: "Abrir @" + task.numero + " " + task.titulo, onclick: () => openTask(task.id) },
      `#${ref.split("#").pop()} · @${task.numero}`)
    : h("span", { title: "Sem card no Tasks" }, "#" + ref.split("#").pop());
  const grade = (value) => h("span", { class: "revisao-avaliacao", "data-tom": REVIEW_GRADES[value] || "neutro" }, value);
  const card = (title, iconName, ...children) => h("section", { class: "metrica-cartao" }, h("h2", {}, icon(iconName), title), ...children);
  const latest = list.revisoes[0];
  return h("section", { class: "metricas revisoes" },
    h("div", { class: "metricas-grade" },
      card(chosen === latest.nome ? "Última revisão" : "Revisão escolhida", "historico",
        h("div", { class: "metrica-numeros" },
          h("div", { class: "metrica-numero" }, h("strong", {}, fmtDate(meta.data)), h("span", {}, "data")),
          h("div", { class: "metrica-numero" }, h("strong", {}, `#${coverage.de_pr} → #${coverage.ate_pr}`), h("span", {}, "PRs cobertos")),
          h("div", { class: "metrica-numero" }, h("strong", {}, String((meta.avaliadas || []).length)), h("span", {}, "entregas avaliadas")),
          h("div", { class: "metrica-numero" }, h("strong", {}, String((meta.propostas || []).length)), h("span", {}, "propostas"))),
        meta.como_foi ? h("p", { class: "revisao-como-foi" }, meta.como_foi) : null,
        h("p", { class: "vazio" }, [coverage.de && coverage.ate ? `Período de ${fmtDate(coverage.de)} a ${fmtDate(coverage.ate)}` : "",
          meta.maquinas?.length ? `máquinas ${meta.maquinas.join(", ")}` : "", meta.agente ? `agente ${meta.agente}` : ""].filter(Boolean).join(" · "))),
      card("Histórico", "lista",
        h("ul", { class: "revisao-historico" }, list.revisoes.map((item) => h("li", {},
          h("button", { type: "button", class: "contexto-opcao", "aria-pressed": String(item.nome === chosen),
            onclick: () => { setPref("analises.revisao", item.nome); render(); } }, fmtDate(item.data)),
          h("span", { class: "metrica-valor" }, `#${item.cobertura?.de_pr} → #${item.cobertura?.ate_pr} · `
            + Object.entries(item.avaliacoes || {}).map(([k, v]) => `${v} ${k}`).join(", ")))))),
      card("Entregas avaliadas", "tarefa",
        h("ul", { class: "revisao-lista" }, (meta.avaliadas || []).map((item) => h("li", {},
          h("div", {}, h("strong", {}, item.entrega), grade(item.avaliacao)),
          item.issues.length ? h("div", { class: "revisao-issues" }, item.issues.map((ref) => taskLink(ref.issue, ref.tarefa))) : null)))),
      (meta.propostas || []).length ? card("Propostas", "alvo",
        h("ul", { class: "revisao-lista" }, meta.propostas.map((item) => h("li", {},
          h("div", {}, item.titulo), item.issue ? h("div", { class: "revisao-issues" }, taskLink(item.issue, item.tarefa)) : null)))) : null),
    linkTaskMentions(h("article", { class: "metrica-cartao markdown revisao-documento" }, markdown(review.documento))));
}

// Um pedido por vez, com espera que cresce (2, 4, 8, 16 e 30 s) enquanto o servidor ainda relê.
const retries = {};
function retryLater(key, pending, again) {
  const entry = retries[key] = retries[key] || { wait: 1000 };
  clearTimeout(entry.timer);
  if (!pending) { delete retries[key]; return; }
  entry.wait = Math.min(entry.wait * 2, 30000);
  entry.timer = setTimeout(again, entry.wait);
}

// A hora da leitura guardada, enquanto a nova não chega ou quando ela falhou.
function readNote(data, kind) {
  if (!data.atualizando && !data.falhou) return null;
  return h("small", { class: kind, role: "status" }, data.falhou ? `Não foi possível atualizar. Lido ${when(data.lido_em)}` : `Lido ${when(data.lido_em)}; atualizando`);
}

// Caixa de decisões: o que espera pela pessoa em todos os chats, nos cards e na fila. "Já resolvi" vale neste navegador.
// `marca`: "depois", "resolvida" ou null, que traz de volta. Fica no Tasks desta máquina e vale em qualquer navegador.
async function markDecision(item, marca) {
  const before = item.marca, texts = { depois: "Deixada para depois.", resolvida: "Marcada como resolvida." };
  item.marca = marca;
  render();
  try {
    await chatRequest("/api/decisoes", { chave: item.chave, marca });
    announce(texts[marca] || "Trazida de volta.");
  } catch (error) {
    item.marca = before;
    render();
    announce("Não foi possível gravar: " + error.message);
  }
}

async function loadDecisions() {
  if (SNAPSHOT || app.decisoesCarregando) return app.decisoesCarregando;
  app.decisoesCarregando = chatRequest("/api/decisoes").then((data) => {
    app.decisoes = { itens: data.decisoes, conferindo: data.conferindo, lido_em: data.lido_em, atualizando: data.atualizando, falhou: data.falhou };
    // as entregas chegam depois, e o guardado é relido por trás
    retryLater("decisoes", data.conferindo || data.atualizando || data.falhou, () => loadDecisions().then(() => { if (currentView() === "perguntas") render(); }));
  },
    (error) => { app.decisoes = { itens: app.decisoes?.itens || [], erro: error.message }; }).finally(() => { app.decisoesCarregando = null; });
  await app.decisoesCarregando;
  if (app.estado) renderTabs();
}

// Tela Agentes (@903): só lê. Os cartões saem primeiro; o que espera a pessoa e o uso das contas chegam depois.
function loadTeam() {
  if (app.equipe && (app.equipe.andando || Date.now() - app.equipe.em < 15000)) return app.equipe;
  // Enquanto a fila de pedidos não termina, ela não recomeça: senão o que ainda ia chegar se perde.
  const reading = app.equipe = { ...app.equipe, andando: true };
  // Os grupos só se separam com as perguntas e o uso na mão: antes disso, quem espera a pessoa sairia em "Parados".
  const whole = () => reading.dados && reading.esperas !== undefined && reading.uso !== undefined;
  const draw = () => { if (whole() && app.equipe === reading && currentView() === "agentes") render(); };
  const arrive = (field) => (value) => { reading[field] = value; draw(); };
  const failed = (part) => (bad, at) => {
    const before = reading.falhas?.[part];
    reading.falhas = { ...reading.falhas, [part]: bad };
    if (at) reading.lidos = { ...reading.lidos, [part]: at };
    if (bad && !before) draw();
  };
  reading.primeira = Promise.all([
    screenRead("/api/tela-agentes", (data) => { reading.erro = ""; arrive("dados")(data); }, failed("dados")).catch((error) => arrive("erro")(error.message)),
    screenRead("/api/tela-agentes/esperas", (data) => { reading.comCoordenadores = data.com_coordenadores; arrive("esperas")(data.esperas); }, failed("esperas"))
      .catch(() => arrive("esperas")(reading.esperas || [])),
    api("/api/uso").then((usage) => { failed("uso")(false, new Date().toISOString()); arrive("uso")(usage); }, () => { failed("uso")(true); arrive("uso")(reading.uso || null); }),
  ]);
  // O resto depois, um de cada vez: juntos, os pedidos pesados se atrasam no mesmo processo.
  reading.tudo = [
    () => screenRead("/api/tela-agentes/conversas", (data) => arrive("conversas")(data.conversas), failed("conversas")),
    () => screenRead("/api/tela-agentes/entregas", (data) => arrive("entregas")(data.entregas)),
  ].reduce((before, next) => before.then(next).catch(() => {}), reading.primeira)
    .finally(() => { reading.andando = false; reading.em = Date.now(); });
  return reading;
}

// Tela com leitura guardada: desenha o que veio e, se o servidor ainda relê ou falhou, busca de novo com espera crescente.
async function screenRead(path, arrive, failed = () => {}) {
  const again = () => { if (currentView() === "agentes") screenRead(path, arrive, failed).catch(() => {}); };
  let data;
  try {
    data = await chatRequest(path);
  } catch (error) {
    failed(true);
    retryLater(path, true, again);
    throw error;
  }
  failed(Boolean(data.falhou), data.lido_em);
  arrive(data);
  retryLater(path, data.atualizando || data.falhou, again);
}

// A releitura periódica e a volta para a aba: com a aba escondida nada é pedido; ao voltar, relê e rearma.
function teamAgain() {
  if (currentView() !== "agentes" || document.hidden) return;
  render();
}

function teamBack() {
  document.documentElement.classList.toggle("dormindo", document.hidden);  // a luz dos agentes para com a aba escondida
  if (document.hidden) return;
  if (currentView() === "mapa") {  // o Mapa relê na hora e rearma a releitura
    if (app.mapaEquipe) app.mapaEquipe.em = 0;
    return render();
  }
  if (currentView() !== "agentes") return;
  if (app.equipe) app.equipe.em = 0;
  teamAgain();
}

const shortFront = (name) => name.replace(/^\+/, "");
const teamCard = (card) => (card ? (card.numero ? `@${card.numero} ` : "") + card.titulo : "");
const teamBoss = (name) => name.replace(/^Orquestrador d[eo] (.)/, (_, letter) => "Orquestrador " + letter.toUpperCase());
const teamChatName = (person) => (person.titulo || "").replace(/^[$%]\d+[\s·:-]*/, "");  // o nome do chat, sem o número

function teamMark(front) {
  return h("i", { class: "agc-marca", "aria-hidden": "true", ...frontColor(front) });
}

function teamName_(name, number, face) {
  return h("span", { class: "agc-nome" }, teamMark(face), h("b", {}, shortFront(name)), number ? h("small", {}, "%" + number) : null);
}

// Ícone do agente: o símbolo do que ele cuida, em traço de 24 por 24.
const TEAM_ICONS = {
  comite: "M12 3.500a2.500 2.500 0 1 0 0 5a2.500 2.500 0 1 0 0-5zM4.500 6a2 2 0 1 0 0 4a2 2 0 1 0 0-4zM19.500 6a2 2 0 1 0 0 4a2 2 0 1 0 0-4zM3 13h18v3.500H3zM6 16.500V21M18 16.500V21",
  orquestrador: "M9 3h6v5h-6zM12 8v4M5 16v-4h14v4M12 12v4M3 16h4v4h-4zM10 16h4v4h-4zM17 16h4v4h-4z",
  memoria: "M3 4h18v5H3zM5 9v11h14V9M9 13h6",
  agentes: "M6 4h6v6H6zM3 20l2-6h8l2 6zM15 5h4v5h-4M17 14h2.5l1.5 6h-3",
  tasks: "M4 4h16v16H4zM8 12l3 3 5-6",
  plugin: "M9 3v5M15 3v5M6 8h12v5l-4 4h-4l-4-4zM12 17v4",
  produto: "M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9",
  rotinas: "M4 11V7h15M16 4l3 3-3 3M20 13v4H5M8 14l-3 3 3 3",
  docs: "M5 3h9l5 5v13H5zM14 3v5h5M9 13h6M9 17h6",
  "fluxo-git": "M4 3h4v4h-4zM4 17h4v4h-4zM16 3h4v4h-4zM6 7v10M18 7v4l-3 3H6",
  metricas: "M4 4v16h17M9 16v-4M13.5 16V7M18 16v-6",
  design: "M4 20l1.5-5.5L16 4l4 4L9.5 18.5zM13.5 6.5l4 4M5.5 14.5l4 4",
  desenvolvedor: "M7 7l-4 5 4 5M17 7l4 5-4 5M14 5l-4 14",
  desenhista: "M12 3a9 9 0 1 0 0 18c1.3 0 2-.8 2-1.8 0-1-1-1.4-1-2.4s.8-1.8 1.8-1.8H17c2.2 0 4-1.7 4-4C21 6.5 17 3 12 3z",
  ia: "M6 6h12v12h-12zM9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3",
};
// As partes cheias do desenho.
const TEAM_FILLS = { ia: "M10 10h4v4h-4z", desenhista: ["6.15 12", "8.15 7.8", "13.15 7.5"].map((ponto) => `M${ponto}a1.35 1.35 0 1 0 2.7 0a1.35 1.35 0 1 0-2.7 0z`).join("") };
const TEAM_ICON = "M8 4h8v7H8zM4 20l2-6h12l2 6z";  // frente sem desenho próprio e chat sem frente

// `gira`: trabalhando, a luz percorre a borda; `acesa`: espera a pessoa. Só o coordenador tem a cor da frente.
function agentIcon(face, size, state = "") {
  const name = face.papel === "orquestrador" ? "orquestrador" : docSlug(shortFront(face.nome || "")), colored = face.papel === "coordenador" && face.cor;
  const mark = h("span", { class: ["agt-icone", state, colored ? "" : "neutro"].filter(Boolean).join(" "), "aria-hidden": "true", ...(colored ? frontColor(face) : {}),
    // atraso pelo número, em múltiplos de 1/60 s: cada luz começa num ponto, e todas mudam no mesmo quadro
    style: `--l:${size}px;--atraso:${(-((face.numero || 0) * 50 % 192) / 60).toFixed(6)}s` },
    state === "gira" ? [h("span", { class: "halo" }, h("i")), h("span", { class: "volta" }, h("i"))] : null);
  mark.insertAdjacentHTML("beforeend", `<svg viewBox="0 0 24 24"><path d="${TEAM_ICONS[name] || TEAM_ICON}"/>${TEAM_FILLS[name] ? `<path class="cheio" d="${TEAM_FILLS[name]}"/>` : ""}</svg>`);
  return mark;
}

// Há quanto tempo; o relógio da página mantém o texto em dia.
const teamAgo = (ts) => (ts ? h("span", { "data-agente-ts": ts }, agentAgo(ts)) : null);

// O que a frente faz: o card em andamento; sem ele, o nome dado ao ajudante ou desenvolvedor que roda. Mensagem nunca.
function teamWork(item) {
  const team = [item.agente, ...item.desenvolvedores].filter(Boolean), card = item.agente?.card || item.fila.find((entry) => entry.fazendo);
  return { card, texto: card?.titulo || team.filter((person) => person.turno).flatMap((person) => person.abertos || []).find(Boolean)
    || teamChatName(item.desenvolvedores.find((person) => person.turno && person.titulo) || {}) };
}

// A mesma coisa em uma linha, com o número do card (tela Mapa).
function teamDoing(item) {
  const { card, texto } = teamWork(item);
  return teamCard(card) || texto;
}

const personWork = (person) => ({ card: person.card, texto: person.card?.titulo || (person.fila || []).find((card) => card.fazendo)?.titulo || (person.abertos || []).find(Boolean) || "" });

// Só pergunta clara (termina em "?") ou pedido de permissão põe alguém em "Precisam de você", coordenador também.
// Chat que a pessoa parou não é pergunta. O que sobra segue na lista, parado.
const clearWait = (item) => !item.parou && (item.permissao || (item.pergunta || item.texto).includes("?"));
const teamAsked = (wait) => wait.pergunta || wait.texto || (wait.parou ? "O chat foi interrompido" : "Aguardando sua permissão");
const teamMore = (waits) => waits.length - 1 + (waits[0].mais || 0);

const TEAM_TALKS = 3;
const TEAM_MESSAGES = 10;

// Coordenador espera a pessoa, trabalha (ele ou a equipe) ou está parado; o que espera com a equipe trabalhando sai nos dois primeiros. A busca marca quem sai da vista, sem tirar da lista.
function teamModel(data, found, reading) {
  const waits = found.filter(clearWait), halted = found.filter((item) => !clearWait(item));
  const of = (test) => waits.filter(test).sort((a, b) => Date.parse(a.em) - Date.parse(b.em));
  const text = (app.busca || "").trim().toLowerCase();
  const matches = (...values) => !text || values.join(" ").toLowerCase().includes(text);
  const bosses = data.orquestradores.map((person, index) => ({ key: "orq" + index, person, waits: person.fora ? [] : of((item) => item.frente === "Orquestrador"),
    face: { nome: teamBoss(person.nome), numero: person.numero, papel: "orquestrador", cor: "" } }));
  const people = data.coordenadores.map((item) => {
    const face = { nome: item.frente, cor: item.cor, numero: item.numero, papel: "coordenador" }, work = teamWork(item);
    const its = of((wait) => wait.frente === item.frente || item.desenvolvedores.some((person) => person.referencia === wait.agente));
    const working = [item.agente, ...item.desenvolvedores].find((person) => person?.turno), text = JSON.stringify(item.desenvolvedores.map((person) => [person.area, otherRole(person) ? person.cargo : "", person.titulo, (person.fila || []).map(teamCard)]));
    return { key: "f" + item.numero, face, item, person: item.agente, waits: its, work, working: Boolean(working), workingSince: working?.desde, group: its.length ? "precisa" : working ? "trabalhando" : "parado",
      since: its.length ? its[0].em : working ? working.desde : item.agente?.ultimo,
      developers: item.desenvolvedores.map((person) => ({ person, waits: of((wait) => wait.agente === person.referencia) })),
      shown: matches("%" + item.numero, item.frente, teamCard(item.agente?.card), item.fila.map(teamCard).join(" "), text, work.texto, its.map(teamAsked).join(" ")) };
  }).sort((a, b) => a.face.numero - b.face.numero);
  // Só coordenador entra em "Precisam de você". Agente sem frente aparece trabalhando, parado no meio ou com pergunta aberta.
  const loose = data.outros.map((person) => {
    const its = of((wait) => wait.agente === person.referencia);
    return { key: "s" + person.referencia, person, waits: its, work: personWork(person), group: "outro",
      since: person.turno ? person.desde : person.ultimo,
      face: { nome: teamChatName(person) || person.referencia.split("@")[0], numero: person.numero, papel: "desenvolvedor", cor: "" },
      shown: matches(person.referencia, teamCard(person.card), person.frase, person.titulo, its.map(teamAsked).join(" ")) };
  }).filter(({ person, waits, shown }) => (text ? shown : person.turno || waits.length || halted.some((wait) => wait.agente === person.referencia)));
  const group = (name) => [...people, ...loose].filter((entry) => entry.group === name);
  const talks = (reading.conversas || []).filter((talk) => matches(talk.entre.map((face) => face.nome + " " + (face.numero || "")).join(" "), talk.assunto, talk.ultimo));
  const usual = talks.filter((talk) => !talk.entre.some((face) => face.nome.startsWith("Recados")));
  return { text, bosses, everyone: [...people, ...loose], precisa: group("precisa").sort((a, b) => Date.parse(a.since) - Date.parse(b.since)),
    trabalhando: people.filter((entry) => entry.working), parado: group("parado"), outro: group("outro"), total: talks.length,
    talks: text || app.equipeConversas ? talks : usual.slice(0, TEAM_TALKS) };
}

const TEAM_PARTS = { dados: "os agentes", esperas: "as perguntas", uso: "o uso", conversas: "as conversas" };

// Leitura que falhou: diz o que não veio e a hora do que está sendo mostrado.
function teamNote(reading) {
  const bad = Object.keys(TEAM_PARTS).filter((part) => reading.falhas?.[part]);
  if (!bad.length) return null;
  const shown = bad.map((part) => reading.lidos?.[part]).filter(Boolean).sort()[0];
  return h("p", { class: "aviso erro", role: "alert" }, "Não foi possível ler " + bad.map((part) => TEAM_PARTS[part]).join(", ").replace(/, ([^,]+)$/, " e $1")
    + (shown ? `. Na tela, o que foi lido ${when(shown)}` : ""));
}

// As duas janelas de cada conta: 5 horas e semana. A conta conectada neste PC vem primeiro. Sem leitura, a conta continua na tela e diz isso.
function teamAccounts(usage) {
  const zone = { timeZone: "America/Sao_Paulo" }, day = (date) => date.toLocaleDateString("pt-BR", { ...zone, day: "2-digit", month: "2-digit" });
  const renews = (iso, hour) => "renova " + (day(new Date(iso)) === day(new Date()) ? "hoje" : day(new Date(iso)))
    + (hour ? " às " + new Date(iso).toLocaleTimeString("pt-BR", { ...zone, hour: "2-digit", minute: "2-digit" }) : "");
  // Antiga: mais de 2 horas, ou a janela já renovou depois dela (o servidor então não manda a leitura da semana).
  const old = (lido, renova) => Date.now() - Date.parse(lido) > 7200000 || Date.parse(renova) <= Date.now();
  const here = (account) => Number(account.conta === usage.conectada);
  return [...(usage?.contas || [])].sort((a, b) => here(b) - here(a)).map((account) => {
    const short = account.curta, week = account.estado !== "sem_dados";
    const read = week && account.leitura, stale = [read && old(read.lido, account.renova) && read.lido, short && old(short.lido, short.renova) && short.lido].filter(Boolean).sort()[0];
    return { nome: account.nome, antiga: stale ? ["lido ", teamAgo(stale)] : week && !read ? "sem leitura nova" : null, limites: [
      { nome: "5 horas", usado: short?.usado ?? null, nota: short?.renova ? renews(short.renova, true) : "" },
      { nome: "Semana", usado: week ? account.usado : null, nota: !week ? "" : [account.estado === "real" ? "" : "estimado",
        account.renova ? renews(account.renova) + (account.renova_aproximada ? " (aproximado)" : "") : "", account.sem_calibragem ? "gasto novo sem calibração" : ""].filter(Boolean).join(" · ") }] };
  });
}

const teamBar = (used) => h("span", { class: "agt-barra", "aria-hidden": "true" }, h("i", { style: `width:${Math.min(100, used)}%` }));

function teamUsage(usage) {
  const accounts = teamAccounts(usage);
  return accounts.length ? h("button", { type: "button", class: "agt-usos", "data-agt": "uso", "data-focus": "agt:uso" }, accounts.map(({ nome, antiga, limites }) =>
    h("span", { class: "agt-uso" + (antiga ? " velha" : "") }, h("b", {}, nome, antiga ? h("small", {}, antiga) : null),
      limites.map(({ nome, usado }) => [h("span", {}, nome), usado === null ? h("span", { class: "sem" }, "sem leitura") : [teamBar(usado), h("span", {}, `${Math.round(usado)}% usado`)]])))) : null;
}

const teamTitle = (text, id, count, state) => h("div", { class: "agt-grupo" }, h("span", { class: "agt-ponto", "data-situacao": state }), h("h2", { id }, text), h("span", { class: "n" }, count || ""));

function teamBossItem({ key, person, waits, face }) {
  const state = person.turno ? ["trabalhando ", teamAgo(person.desde)] : waits.length ? h("span", { class: "agt-selo laranja" }, "espera você ", teamAgo(waits[0].em))
    : person.ultimo ? [person.fora ? "visto " : "parado ", teamAgo(person.ultimo)] : "sem chat neste PC";
  const body = [agentIcon(face, 36, person.fora ? "" : "aqui"), h("b", {}, face.nome, person.fora ? null : h("span", { class: "agt-selo acento" }, "neste PC")), h("small", {}, state)];
  return person.fora ? h("div", { class: "agt-orq longe", "data-chave": key }, body)
    : h("button", { type: "button", class: "agt-orq", "data-chave": key, "data-agt": "painel", "data-focus": "agt:" + key }, body);
}

const teamChat = (link, name, kind = "") => (link ? h("a", { class: "botao primario" + kind, href: link }, "Abrir o chat", h("span", { class: "sr-only" }, " de " + name)) : null);
const teamAskClass = (text) => "agt-pergunta" + (text.length > 260 ? " enorme" : text.length > 150 ? " longa" : "");
// A chave é a da pergunta: outra pergunta é outro parágrafo, que entra em cena; a mesma fica como está.
const teamAskText = ({ waits }) => [h("p", { "data-chave": waits[0].chave }, teamAsked(waits[0])), teamMore(waits) ? h("small", {}, `e mais ${teamMore(waits)}`) : null];

// Um bloco só: a pergunta escolhida à esquerda e quem espera à direita, do que espera há mais tempo para o mais novo.
function teamAsks(list, chosen, moved) {
  const seen = list.filter((entry) => entry.shown), many = seen.length > 4, title = teamTitle("Precisam de você", "agt-t-pre", seen.length, "pede");
  if (!seen.length) return [title, h("p", { class: "agt-ninguem-espera" }, app.equipe?.falhas?.esperas && !app.equipe.lidos?.esperas ? "As perguntas não foram lidas." : "Ninguém espera você agora.")];
  const tab = (entry) => h("button", { type: "button", role: "tab", class: "agt-quem", id: "agt-a-" + entry.key, "data-chave": entry.key, "data-agt": "foco", "data-focus": "agt:" + entry.key,
    "aria-controls": "agt-pergunta", "aria-selected": String(entry === chosen), tabindex: entry === chosen ? "0" : "-1" }, agentIcon(entry.face, many ? 36 : 46, "acesa"),
    h("span", {}, h("span", { class: "agt-cab" }, h("b", {}, shortFront(entry.face.nome)), h("span", { class: "agt-tempo" }, teamAgo(entry.since))), h("span", { class: "agt-trecho" }, teamAsked(entry.waits[0]))),
    many ? h("span", { class: "agt-balao", "aria-hidden": "true" }, teamAsked(entry.waits[0])) : null);
  return [title, h("div", { class: "agt-mesa" + (seen.length === 1 ? " uma" : "") },
    h("div", { class: "agt-elenco" + (many ? " muitos" : ""), role: "tablist", "aria-labelledby": "agt-t-pre" }, seen.map(tab)),
    h("div", { class: "agt-ficha" },
      h("div", { id: "agt-pergunta", role: "tabpanel", "aria-labelledby": "agt-a-" + chosen.key, class: teamAskClass(teamAsked(chosen.waits[0])) + (moved ? " troca" : "") }, teamAskText(chosen)),
      h("div", { class: "agt-pe" }, teamChat(chosen.waits[0].link, shortFront(chosen.face.nome), " grande"),
        h("button", { type: "button", class: "botao discreto", "data-agt": "painel", "data-de": chosen.key, "data-focus": "agt:detalhes" }, "Ver detalhes"))))];
}

const teamItem = (entry, ...content) => h("button", { type: "button", hidden: !entry.shown, "data-chave": entry.key, "data-agt": "painel", "data-focus": "agt:" + entry.key }, content);
const teamSeen = (list) => list.filter((entry) => entry.shown).length;

// O cargo: o plano "$8: telas" faz do $8 desenvolvedor de telas; "$9: especialista em testes" já diz o cargo.
// Outro cargo, assumido pelo agente, vale mais que o plano; a área só aparece se o nome do cargo não a disser.
const TEAM_ROLE = "Desenvolvedor";
const otherRole = (person) => Boolean(person.cargo && person.cargo !== TEAM_ROLE);
function teamRole(person) {
  const area = person.area || "";
  if (otherRole(person)) return [person.cargo, ` ${person.cargo}`.toLowerCase().endsWith(" " + area.toLowerCase()) ? "" : area].filter(Boolean).join(" · ");
  return /^especialista\b/i.test(area) ? area.replace(/^./, (letter) => letter.toUpperCase()) : [TEAM_ROLE, area].filter(Boolean).join(" · ");
}
const PLAIN_HELPERS = ["", "general-purpose", "claude", "fork", "explore", "plan", "web-fetch"];  // sem especialidade própria
const helperRole = (type) => (PLAIN_HELPERS.includes(type.toLowerCase()) ? "Ajudante" : "Especialista · " + type.split(":").pop().replace(/-/g, " "));
const itself = (person) => Boolean(person?.turno && person.proprio !== false);  // o chat dele trabalha, e não só os ajudantes

const teamHelpers = (person) => (person?.ajudantes || []).map((helper, index) => h("div", { class: "agt-membro", "data-chave": "aj" + index },
  h("b", {}, helperRole(helper.tipo)), h("span", { class: "agt-oque" }, helper.descricao || "Sem descrição do trabalho"), h("span", { class: "agt-selo azul" }, "trabalhando")));

// A fila por etapa: o que está sendo feito primeiro, depois "Pronto para dev" e as outras; em cada uma, a ordem do plano.
function queueGroups(cards) {
  const groups = new Map(), rank = (name) => (name === "Fazendo" ? 0 : name === "Pronto para dev" ? 1 : 2);
  for (const card of cards) {
    const name = card.fazendo ? "Fazendo" : card.etapa || "Sem etapa";
    groups.set(name, [...(groups.get(name) || []), card]);
  }
  return [...groups].sort(([a], [b]) => rank(a) - rank(b));
}

const teamQueue = (cards) => (cards.length ? queueGroups(cards).map(([name, list]) => h("section", { class: "agt-etapa", "data-chave": "e" + name, "data-etapa": name === "Fazendo" ? "faz" : name === "Pronto para dev" ? "pronto" : null },
  h("h4", {}, h("span", { class: "agt-ponto", "data-situacao": name === "Fazendo" ? "faz" : name === "Pronto para dev" ? "pronto" : null }), name, h("small", {}, list.length)),
  h("ol", { class: "agt-fila" }, list.map((card) => h("li", { "data-chave": card.id }, teamTask(card, [card.numero ? h("span", { class: "ref" }, "@" + card.numero) : null, h("span", {}, card.titulo)])))))) : h("p", { class: "agt-nota" }, "Sem cards na fila."));
const queueSize = (cards) => h("small", {}, cards.length ? `${cards.length} na fila` : "sem fila");

// Uma coluna da equipe: quem é e a situação em cima; aberta, os ajudantes e a fila.
function teamMember(entry, person) {
  const name = "$" + person.numero, queue = person.fila || [];
  return h("details", { class: "agt-membro", "data-chave": "m" + person.referencia }, h("summary", { "data-focus": `agt:m:${entry.key}:${person.referencia}` },
    agentIcon({ nome: /desenhista/i.test(person.cargo || "") ? "desenhista" : "desenvolvedor", numero: person.numero, papel: "desenvolvedor", cor: "" }, 30, itself(person) ? "gira" : ""),
    h("span", { class: "agt-quem-e" }, h("b", {}, name, " ", h("span", { class: "agt-cargo" }, teamRole(person))),
      h("span", { class: "agt-situacao" }, person.turno ? h("span", { class: "agt-selo azul" }, "trabalhando ", teamAgo(person.desde)) : h("span", { class: "agt-tempo" }, "parado ", teamAgo(person.ultimo)), queueSize(queue)),
      person.turno ? h("span", { class: "agt-oque" }, queue.find((card) => card.fazendo)?.titulo || personWork(person).texto || teamChatName(person) || "Sem descrição do trabalho") : null)),
    h("div", { class: "agt-dentro" }, teamHelpers(person), teamQueue(queue), person.link ? h("a", { class: "botao pequeno", href: person.link }, "Abrir o chat", h("span", { class: "sr-only" }, " de " + name)) : null));
}

// As filas do coordenador que não são de alguém da equipe: a dele e as dos planos sem dono.
const looseQueues = (item) => [...(item.fila?.length ? [{ titulo: "Fila do coordenador", fila: item.fila, dono: true }] : []), ...(item.filas_livres || [])];

// O total da equipe e quantas em cada etapa, uma vez por tarefa.
function teamTotal(item) {
  const cards = [...new Map([...item.desenvolvedores.flatMap((person) => person.fila || []), ...looseQueues(item).flatMap((plan) => plan.fila)].map((card) => [card.id, card])).values()];
  const stage = (name, many) => (name === "Pronto para dev" ? `${many} ${many === 1 ? "pronta" : "prontas"} para dev` : `${many} ${name.toLowerCase()}`);
  return { total: cards.length, etapas: queueGroups(cards).map(([name, list]) => [name, stage(name, list.length)]) };
}

function teamCount(item) {
  const { total, etapas } = teamTotal(item);
  return total ? h("span", { class: "agt-total" }, h("b", {}, `${total} ${total === 1 ? "tarefa" : "tarefas"}`),
    etapas.map(([name, text]) => h("span", { class: "agt-selo" + (name === "Fazendo" ? " azul" : name === "Pronto para dev" ? " verde" : "") }, text))) : null;
}

// Quem trabalha para o coordenador e quem tem fila, com o cargo; cada um abre a própria fila.
function teamCrew(entry) {
  const { item } = entry, crew = item.desenvolvedores.filter((person) => person.turno || person.fila?.length), helpers = item.agente?.ajudantes || [], free = looseQueues(item);
  const busy = crew.filter((person) => person.turno).length + helpers.length, many = crew.length + helpers.length;
  if (!many && !free.length) return null;
  return h("details", { class: "agt-equipe", "data-chave": "eq" + entry.key }, h("summary", { "data-focus": "agt:eq:" + entry.key }, many ? `Equipe: ${busy} de ${many} trabalhando` : "Fila", teamCount(item)),
    h("div", { class: "agt-membros" }, crew.map((person) => teamMember(entry, person)), teamHelpers(item.agente),
      free.map((plan, index) => h("details", { class: "agt-membro", "data-chave": "livre" + index }, h("summary", { "data-focus": `agt:livre:${entry.key}:${index}` }, h("span", { class: "agt-quem-e" }, h("b", {}, plan.titulo), h("span", { class: "agt-situacao" }, h("span", { class: "agt-tempo" }, plan.dono ? "Do próprio coordenador" : "Fila sem dono"), queueSize(plan.fila)))),
        h("div", { class: "agt-dentro" }, teamQueue(plan.fila))))));
}

function teamWorking(list) {
  return [teamTitle("Trabalhando", "agt-t-tra", teamSeen(list), "faz"), list.length ? h("div", { class: "agt-quatro" }, list.map((entry) =>
    h("div", { class: "agt-frente", "data-chave": "t" + entry.key, hidden: !entry.shown }, h("button", { type: "button", "data-chave": entry.key, "data-agt": "painel", "data-focus": "agt:t:" + entry.key },
      agentIcon(entry.face, 42, itself(entry.item.agente) ? "gira" : ""), h("span", {},
        h("span", { class: "agt-cab" }, h("b", {}, shortFront(entry.face.nome)), h("span", { class: "agt-tempo" }, teamAgo(entry.workingSince))),
        h("span", { class: "agt-faz" + (entry.work.texto ? "" : " vazio") }, entry.work.texto || "Sem descrição do trabalho"))), teamCrew(entry)))) : h("p", { class: "agt-ninguem" }, "Ninguém trabalhando agora.")];
}

function teamStopped(list, others) {
  return [teamTitle("Parados", "agt-t-par", teamSeen(list), "para"), h("div", { class: "agt-vagas" }, list.map((entry) =>
    teamItem(entry, agentIcon(entry.face, 30), h("b", {}, shortFront(entry.face.nome)), h("span", { class: "agt-tempo" }, entry.since ? teamAgo(entry.since) : "sem chat neste PC")))),
    others.length ? h("details", { class: "agt-outros" }, h("summary", { "data-focus": "agt:outros" }, `Outros agentes (${others.length})`), others.map((entry) =>
      teamItem(entry, h("b", {}, entry.face.nome), entry.person.turno ? "trabalhando " : "parado ", teamAgo(entry.since)))) : null];
}

// Cada ponta da conversa: o ícone e o nome; o desenvolvedor leva o número, porque o nome é o da frente.
const teamSide = (face) => [agentIcon(face, 24), h("b", {}, shortFront(face.nome)), face.papel === "desenvolvedor" && face.numero ? h("span", { class: "agt-num" }, "$" + face.numero) : null];
const teamPair = ([from, to]) => [teamSide(from), h("span", { class: "seta" }, icon("seta")), h("span", { class: "sr-only" }, "para"), teamSide(to)];

function teamTalks({ text, total, talks }, reading) {
  return [h("div", { class: "agt-grupo" }, h("h2", { id: "agt-t-con" }, "Conversas entre agentes"), !text && (app.equipeConversas || total > talks.length)
    ? h("button", { type: "button", class: "botao discreto", "data-agt": "todas", "data-focus": "agt:todas" }, app.equipeConversas ? "Mostrar só as últimas" : `Ver todas (${total})`) : null),
    talks.length ? talks.map((talk) => h("button", { type: "button", class: "agt-conversa", "data-chave": talk.chave, "data-agt": "conversa", "data-focus": "agt:c" + talk.chave },
      h("span", { class: "agt-par" }, teamPair(talk.entre)), h("span", { class: "agt-assunto", title: talk.assunto }, talk.assunto), h("span", { class: "agt-tempo" }, teamAgo(talk.em))))
      : h("p", { class: "agt-ninguem" }, reading.conversas ? "Nenhum recado nas últimas 24 horas." : reading.falhas?.conversas ? "As conversas não foram lidas." : "Lendo as conversas…")];
}

function teamDraw(model, usage, reading, chosen) {
  const { text, precisa, trabalhando, parado, outro, talks } = model, none = (list) => !!text && !teamSeen(list), stopped = [...parado, ...outro];
  const section = (kind, title, hidden, content) => h("section", { class: kind, "aria-labelledby": title, hidden }, content);
  return [teamNote(reading), h("div", { class: "agt-estado" }, h("div", { class: "agt-orqs" }, model.bosses.map(teamBossItem)), teamUsage(usage)),
    section("agt-solto", "agt-t-tra", none(trabalhando), teamWorking(trabalhando)),
    section("agt-precisam", "agt-t-pre", none(precisa), teamAsks(precisa, chosen)),
    section("agt-parados agt-bandeja", "agt-t-par", none(stopped) || !stopped.length, teamStopped(parado, outro)),
    section("agt-conversas agt-bandeja", "agt-t-con", !!text && !talks.length, teamTalks(model, reading)),
    text && !talks.length && [precisa, trabalhando, stopped].every(none) ? h("p", { class: "agt-vazio" }, "Nenhum agente ou conversa com esse texto.") : null];
}

// Iguala os filhos de `old` aos de `next` trocando só o que mudou: o que continua igual fica no lugar, com o foco, a rolagem e a luz.
function patchChildren(old, next) {
  const kind = (node) => [node.nodeName, node.dataset?.chave ?? node.getAttribute?.("class")?.split(" ")[0]].join(" ");
  const before = [...old.childNodes], pairs = [...next.childNodes].map((node) => {
    const index = before.findIndex((other) => kind(other) === kind(node));
    return [node, index < 0 ? null : before.splice(index, 1)[0]];
  });
  before.forEach((node) => node.remove());
  let place = old.firstChild;
  for (const [node, kept] of pairs) {
    if (!kept) { old.insertBefore(node, place); continue; }
    if (kept === place) place = place.nextSibling; else old.insertBefore(kept, place);
    if (kept.isEqualNode(node)) continue;
    if (kept.nodeType !== 1) { kept.data = node.data; continue; }
    for (const { name } of [...kept.attributes]) if (!node.hasAttribute(name) && !["open", "data-fora"].includes(name)) kept.removeAttribute(name);
    for (const { name, value } of node.attributes) if (kept.getAttribute(name) !== value) kept.setAttribute(name, value);
    patchChildren(kept, node);
  }
}

// A tela é um nó só enquanto a página vive: cada leitura muda o que mudou, sem redesenhar o resto.
function teamPage(data, found, usage, reading) {
  const screen = app.equipeTela ||= { node: teamRoot() };
  Object.assign(screen, { usage, model: teamModel(data, found, reading) });
  clearTimeout(app.equipeTimer);  // a pergunta respondida some em até um minuto
  app.equipeTimer = setTimeout(teamAgain, 45000);
  patchChildren(screen.node, h("div", {}, teamDraw(screen.model, usage, reading, teamChosen(screen))));
  if (screen.model.text) for (const details of screen.node.querySelectorAll(".agt-outros")) details.open = true;
  teamPlace(screen.node);
  teamMeasure();
  setTimeout(teamLights);  // depois de a tela entrar na página
  return screen.node;
}

function teamChosen({ model, foco }) {
  const seen = model.precisa.filter((entry) => entry.shown);
  return seen.find((entry) => entry.key === foco) || seen[0];
}

function teamFocus(key) {
  const screen = app.equipeTela;
  if (teamChosen(screen)?.key === key) return;
  screen.foco = key;
  patchChildren(screen.node.querySelector(".agt-precisam"), h("div", {}, teamAsks(screen.model.precisa, teamChosen(screen), true)));
}

function teamClick(event) {
  const target = event.target.closest("[data-agt]"), { model, usage } = app.equipeTela;
  if (!target) return;
  const key = target.dataset.de || target.dataset.chave, action = target.dataset.agt;
  if (action === "foco") teamFocus(key);
  else if (action === "uso") openUsage(usage);
  else if (action === "todas") { app.equipeConversas = !app.equipeConversas; render(); }
  else if (action === "conversa") openTalk(model.talks.find((talk) => talk.chave === key));
  else {
    const { face, person, waits, developers, item, work, working } = [...model.bosses, ...model.everyone].find((entry) => entry.key === key);
    openTeamPanel(face, person, waits, developers, item?.fila, working || person?.turno ? work : null);
  }
}

function teamKeys(event) {
  const tabs = [...event.currentTarget.querySelectorAll(".agt-quem")], at = tabs.indexOf(event.target.closest(".agt-quem"));
  const next = { ArrowRight: at + 1, ArrowDown: at + 1, ArrowLeft: at - 1, ArrowUp: at - 1, Home: 0, End: tabs.length - 1 }[event.key];
  if (at < 0 || next === undefined || event.ctrlKey || event.altKey || event.metaKey) return;
  event.preventDefault();
  const tab = tabs[(next + tabs.length) % tabs.length];
  teamFocus(tab.dataset.chave);
  tab.focus();
}

function teamRoot() {
  const node = h("div", { class: "agt-tela", onclick: teamClick, onkeydown: teamKeys });
  node.addEventListener("toggle", () => teamPlace(node), true);  // `toggle` não sobe: só a captura vê
  new ResizeObserver(() => teamMeasure()).observe(node);
  document.fonts.ready.then(() => teamMeasure(true));
  return node;
}

// A ficha tem a altura da maior pergunta: trocar não empurra o resto da tela.
// Com uma equipe aberta, os outros coordenadores vão para a coluna da direita; sem nenhuma, ou com todas, não há coluna.
function teamPlace(node = app.equipeTela?.node) {
  const grid = node?.querySelector(".agt-quatro");
  if (!grid) return;
  const fronts = [...grid.children].filter((item) => !item.hidden), open = fronts.filter((item) => item.querySelector(":scope > .agt-equipe[open]"));
  grid.dataset.lado = open.length && open.length < fronts.length ? (open.length === 1 ? "uma" : "varias") : "";
  grid.style.setProperty("--fechadas", fronts.length - open.length || 1);
}

function teamMeasure(again = false) {
  const screen = app.equipeTela, shown = screen?.node.querySelector(".agt-pergunta");
  if (!shown?.offsetWidth) return;
  const seen = screen.model.precisa.filter((entry) => entry.shown), mark = [shown.offsetWidth, ...seen.map(({ waits }) => teamAsked(waits[0]) + teamMore(waits))].join("|");
  if (mark === screen.medida && !again) return;
  screen.medida = mark;
  const probe = h("div", { "aria-hidden": "true", style: `--altura:0px;position:absolute;visibility:hidden;width:${shown.offsetWidth}px` });
  shown.after(probe);
  screen.node.style.setProperty("--altura", Math.max(...seen.map((entry) => {
    probe.className = teamAskClass(teamAsked(entry.waits[0]));
    return Math.ceil(fill(probe, teamAskText(entry)).getBoundingClientRect().height);
  })) + "px");
  probe.remove();
}

// As luzes giram juntas, no mesmo quadro, e a de quem saiu da vista para.
const teamAway = globalThis.IntersectionObserver ? new IntersectionObserver((entries) => {
  for (const { target, isIntersecting } of entries) target.toggleAttribute("data-fora", !isIntersecting);
}) : null;

function teamLights() {
  const marks = [...document.querySelectorAll(".agt-tela .agt-icone.gira")];
  marks.forEach((mark) => teamAway?.observe(mark));
  const lights = marks.flatMap((mark) => mark.getAnimations({ subtree: true })).filter((light) => light.playState === "running" && light.startTime !== null);
  const start = Math.min(...lights.map((light) => light.startTime));
  for (const light of lights) if (light.startTime !== start) light.startTime = start;
}

// Painel: partes definidas, o mais útil primeiro.
// Ocupa o lugar do card, uma folha por vez. O mesmo nome, clicado de novo, fecha: aí, ou se a pessoa desistir, devolve 0.
function startPanel(key) {
  const panel = document.getElementById("painel");
  if (app.gestoVezes > 1 && app.folhaFechada === key) return 0;
  if (app.folha === key && panel.classList.contains("aberto") && !app.gesto?.closest?.("#painel")) {
    if (!(app.gestoVezes > 1)) closeSame();
    return 0;
  }
  if (!leaveCard()) return 0;
  app.painelLembretes = false;
  app.painelTarefa = null;
  const from = app.gesto?.closest?.("[data-k], [data-de], [data-chave]")?.dataset || {};
  app.folhaDe = from.k || from.de || from.chave;
  return beginPanel("folha", key);
}

function teamPanel(mark, title, note, ...body) {
  fill(document.getElementById("painel"), h("header", { class: "agt-topo" }, mark, h("div", {}, h("h2", { id: "painel-titulo", tabindex: "-1" }, title), note ? h("p", {}, note) : null),
    h("button", { type: "button", class: "botao-icone discreto", title: "Fechar", "aria-label": "Fechar painel", onclick: leavePanel }, icon("fechar"))), h("div", { class: "agt-corpo" }, body));
  focusPanel();
}

const teamPart = (title, count, ...content) => h("section", { class: "agt-parte" }, title ? h("h3", {}, title, count ? h("span", { class: "n" }, count) : null) : null, content);
const teamTask = (card, text = teamCard(card)) => h("button", { type: "button", class: "agt-card", onclick: () => openTask(card.id) }, text);
const teamList = (items) => h("ul", { class: "agt-linhas" }, items.map((item) => h("li", {}, item)));

function openUsage(usage) {
  if (!startPanel("uso")) return;
  teamPanel(null, "Uso", "Quanto já foi usado de cada conta", teamAccounts(usage).map((account) => teamPart(account.nome, account.antiga,
    account.limites.map(({ nome, usado, nota }) => h("div", { class: "agt-janela" }, h("div", {}, h("span", {}, nome), h("span", {}, usado === null ? "sem leitura" : Math.round(usado) + "%")),
      usado === null ? null : teamBar(usado), nota ? h("small", {}, nota) : null)))));
}

function teamDevelopers(face, developers) {
  const old = developers.filter(({ person, waits }) => !person.turno && !waits.length && Date.now() - Date.parse(person.ultimo) > 86400000);
  const list = (items) => teamList(items.map(({ person, waits }) => h("button", { type: "button", class: "agt-card agt-dev",
    onclick: () => openTeamPanel({ ...face, numero: person.numero, papel: "desenvolvedor" }, person, waits, [], person.fila || [], person.turno ? personWork(person) : null) },
    h("span", { class: "agt-num" }, "$" + person.numero), h("span", {}, person.card?.titulo || teamChatName(person) || "Sem descrição do trabalho"),
    person.turno ? h("span", { class: "agt-selo azul" }, "trabalhando") : waits.length ? h("span", { class: "agt-selo laranja" }, "espera você") : h("span", { class: "agt-tempo" }, agentAgo(person.ultimo)))));
  return [list(developers.filter((item) => !old.includes(item))),
    old.length ? h("details", { class: "agt-outros" }, h("summary", {}, `${old.length} ${old.length > 1 ? "parados" : "parado"}`), list(old)) : null];
}

const personState = (person) => (person?.turno ? "trabalhando " + agentAgo(person.desde) : person?.ultimo ? (person.fora ? "visto " : "parado ") + agentAgo(person.ultimo) : "sem chat neste PC").trim();

// Com os painéis ligados, a decisão abre no painel Decisões, sem trocar de tela; sem eles, na tela.
function showDecision(key) {
  if (window.Paineis?.mesa && window.Paineis.conteudos.some((panel) => panel.id === "decisoes")) {
    return window.dispatchEvent(new CustomEvent("mesa:abrir", { detail: { id: "decisoes", foco: key } }));
  }
  (app.decisoesTexto = app.decisoesTexto || new Set()).add(key);
  app.decisoesAbrir = key;
  location.hash = "perguntas";
}

function openTeamPanel(face, person, waits, developers = [], queue = [], work = null) {
  if (!startPanel(["agente", face.papel, face.numero || face.nome, person?.fora ? "fora" : ""].join(":"))) return;
  const name = shortFront(face.nome), boss = face.papel === "orquestrador", said = h("div", {});
  const show = (data) => {
    if (!data.mensagem) return;
    const fields = (data.campos || []).filter(([label]) => ["Resultado", "Mudou", "Próxima etapa"].includes(label));
    fill(said, teamPart("Última mensagem", when(data.mensagem.em), fields.map(([label, value]) => h("p", { class: "agt-nota" }, h("b", {}, label + ": "), value)),
      h("details", { class: "agt-outros" }, h("summary", {}, "Ler a mensagem inteira"), h("div", { class: "ler" }, markdown(data.mensagem.texto))),
      data.coordenador ? h("p", { class: "agt-nota" }, "Responde: " + data.coordenador) : null));
  };
  const asks = waits.map((wait) => h("section", { class: "agt-parte pede" }, h("p", { class: "agt-fala" }, wait.texto || teamAsked(wait)),
    wait.recomendacao ? h("p", { class: "agt-nota" }, "Recomendação: " + wait.recomendacao.replace(/^recomendo[\s:,]*/i, "").replace(/\.$/, "")) : null,
    h("div", { class: "agt-pe" }, teamChat(wait.link, name), h("button", { type: "button", class: "botao discreto",
      onclick: () => { closePanel(false); showDecision(wait.chave); } }, "Ver em Decisões"))));
  const chat = person?.link && !waits.length ? h("div", { class: "agt-pe" }, teamChat(person.link, name)) : null;
  const mixed = developers.some((item) => otherRole(item.person)), hands = developers.filter((item) => item.person.turno).length, helpers = (person?.abertos || []).filter((text) => text && text !== work?.texto);
  const doing = work ? teamPart("Fazendo agora", "", h("p", { class: "agt-fala" }, work.texto || "Sem descrição do trabalho"),
    work.card?.numero || hands ? h("p", { class: "agt-nota" }, work.card?.numero ? teamTask(work.card, "@" + work.card.numero) : null, work.card?.numero && hands ? " · " : null,
      hands ? `${hands} ${mixed ? "da equipe" : hands > 1 ? "desenvolvedores" : "desenvolvedor"}` : null) : null,
    helpers.length ? h("p", { class: "agt-nota" }, "Ajudantes: " + helpers.join(", ")) : null, chat) : waits.length ? null : teamPart("", "", h("p", { class: "agt-nota" }, "Sem trabalho em andamento."), chat);
  const places = (app.equipe?.dados?.orquestradores || []).map((item) => h("section", { class: "agt-parte agt-lugar" + (item.fora ? "" : " aqui") },
    h("h3", {}, teamBoss(item.nome).replace("Orquestrador ", ""), item.fora ? null : h("span", { class: "agt-selo acento" }, "neste PC")), h("p", {}, personState(item)), item.fora ? null : teamChat(item.link, name)));
  const lined = [...queue].sort((a, b) => Boolean(b.fazendo) - Boolean(a.fazendo));
  const queued = (card) => h("li", { class: "agt-tarefa" }, teamTask(card, card.titulo), h("span", { class: "agt-selo" + (card.fazendo ? " azul" : "") }, card.fazendo ? "fazendo" : card.etapa.toLowerCase()),
    card.numero ? h("span", { class: "ref" }, "@" + card.numero) : null);
  const talks = (app.equipe?.conversas || []).filter((talk) => talk.entre.some((side) => side.papel === face.papel && side.numero === face.numero)).slice(0, 3);
  const arrived = face.papel === "coordenador" ? (app.equipe?.entregas || []).filter((item) => item.frente?.numero === face.numero) : [];
  teamPanel(agentIcon(face, 52, boss ? "aqui" : waits.length ? "acesa" : work && itself(person) ? "gira" : ""),
    [boss ? "Orquestrador" : name, face.numero ? h("span", { class: "agt-num" }, (face.papel === "coordenador" ? "%" : "$") + face.numero) : null],
    boss ? "Distribui o trabalho" : waits.length ? h("span", { class: "agt-selo laranja" }, "Espera você " + agentAgo(waits[0].em))
      : work ? h("span", { class: "agt-selo azul" }, ["Trabalhando", agentAgo(person?.desde)].filter(Boolean).join(" · ")) : h("span", { class: "agt-selo" }, personState(person).replace(/^./, (letter) => letter.toUpperCase())),
    asks, boss ? h("div", { class: "agt-dois" }, places) : doing,
    queue.length ? teamPart("Na fila", queue.length, h("ul", { class: "agt-linhas" }, lined.slice(0, 5).map(queued)), lined.length > 5 ? h("button", { type: "button", class: "botao discreto", onclick: (event) => {
      event.stopPropagation(); event.target.previousSibling.append(...lined.slice(5).map(queued)); event.target.remove();
    } }, `Ver todas (${lined.length})`) : null) : null,
    talks.length ? teamPart("Conversas recentes", "", teamList(talks.map((talk) => h("button", { type: "button", class: "agt-card", onclick: () => openTalk(talk) },
      h("span", { class: "agt-par" }, teamPair(talk.entre), h("span", { class: "agt-tempo" }, agentAgo(talk.em))), h("span", { class: "agt-sobre" }, talk.assunto))))) : null,
    developers.length ? teamPart(mixed ? "Equipe" : "Desenvolvedores", "", teamDevelopers(face, developers)) : null,
    arrived.length ? teamPart("Pronto, chega na próxima sincronização", "", teamList(arrived.map((item) => (item.card ? teamTask(item.card, item.titulo) : item.titulo)))) : null, said);
  if (person?.mensagem) show({ mensagem: person.mensagem, campos: person.campos });
  else if (person?.referencia) chatRequest("/api/tela-agentes/" + encodeURIComponent(person.referencia)).then(
    show, () => fill(said, h("p", { class: "agt-nota" }, "Não consegui ler a última mensagem.")));  // só no próprio nó: vale também para a folha guardada pelo "Voltar"
}

// Recado longo mostra as primeiras linhas; o resto abre no próprio lugar.
function talkText(text) {
  const long = text.length > 420 || text.split("\n").length > 6;
  const body = h("div", { class: "ler" + (long ? " agt-curto" : "") }, markdown(text));
  return long ? [body, h("button", { type: "button", class: "link", onclick: (event) => { body.classList.remove("agt-curto"); event.currentTarget.remove(); } }, "Ler inteiro")] : body;
}

function openTalk(talk) {
  if (!startPanel("conversa:" + talk.chave)) return;
  const said = h("div", { class: "agt-lido" }, loadingState());
  teamPanel(null, talk.entre.map((face) => shortFront(face.nome) + (face.papel === "desenvolvedor" && face.numero ? " $" + face.numero : "")).join(" e "), "Recados das últimas 24 horas", said);
  chatRequest("/api/tela-agentes/conversa/" + talk.chave).then((data) => {
    const all = data.assuntos.flatMap((subject) => subject.mensagens.map((message) => ({ ...message, card: subject.card })))
      .sort((a, b) => Date.parse(b.em) - Date.parse(a.em));
    const draw = (many) => {
      const blocks = []; // recados seguidos do mesmo card ficam sob um título só
      for (const message of all.slice(0, many)) {
        const last = blocks[blocks.length - 1];
        if (last && last.card?.id === message.card?.id) last.messages.push(message);
        else blocks.push({ card: message.card, messages: [message] });
      }
      fill(said, blocks.map((block) => teamPart(block.card ? teamTask(block.card) : "", "", teamList(block.messages.map((message) =>
        [h("p", { class: "agt-par" }, teamSide(message.quem), h("span", { class: "agt-tempo" }, when(message.em))), talkText(message.texto)])))),
        all.length > many ? h("button", { type: "button", class: "botao", "data-focus": "agt-anteriores", onclick: () => draw(many + TEAM_MESSAGES) },
          `Ver anteriores (${all.length - many})`) : null);
    };
    draw(TEAM_MESSAGES);
  }, () => fill(said, h("p", { class: "agt-nota" }, "Não consegui ler a conversa.")));
}

// O que espera uma resposta: pergunta de chat ou card sem marca. Tarefa confidencial bloqueada neste computador fica de fora.
function openDecisions() {
  const blocked = new Set([...(app.estado?.mapa_ocultos || []), ...(app.estado?.tarefas || []).filter((card) => card.confidencial === "bloqueado").map((card) => card.id)]);
  return (app.decisoes?.itens || []).filter((item) => ["chat", "card"].includes(item.origem) && !item.marca && !blocked.has(item.tarefa));
}

// Da equipe (coordenador, desenvolvedor de uma frente ou Orquestrador). O resto fica em "Outros chats".
const fromTeam = (item) => item.equipe !== false;

// O contador do menu e o do painel contam o mesmo: as perguntas da equipe.
function decisionsWaiting() {
  return app.decisoes ? openDecisions().filter(fromTeam).length : SNAPSHOT ? app.estado.perguntas.length : 0;
}

// A cor é da frente; o CSS a lê pelo nome. `-quadrado` é só a cor repetida, da décima frente em diante: o ícone e o nome dizem de quem é.
function frontColor(front) {
  return { "data-cor": (front.cor || "").replace("-quadrado", "") };
}

// Card de um coordenador: linha da cor no topo.
function frontCard(front) {
  return front?.papel === "coordenador" ? { "data-frente-linha": "", ...frontColor(front) } : {};
}

// Coordenador ou desenvolvedor de uma frente: a cor dela, sempre junto do número e do nome.
function frontTag(front, text) {
  return h("span", { class: "frente-tag", "data-papel": front.papel, title: front.papel === "desenvolvedor" ? `${front.cargo || TEAM_ROLE} do ${front.nome}` : null, ...frontColor(front) },
    h("b", {}, front.numero ? (front.papel === "coordenador" ? "%" : "$") + front.numero : front.nome.replace(/^\+/, "")[0]),
    h("span", {}, text?.replace(/^[$%]\d+[\s·]*/, "") || front.nome));
}

function frontName(front) {
  return (front.numero ? (front.papel === "coordenador" ? "%" : "$") + front.numero + " · " : "") + front.nome;
}

function decisionCard(item) {
  const opened = app.decisoesTexto = app.decisoesTexto || new Set(), open = opened.has(item.chave), name = item.nome;
  const toggle = () => { if (open) opened.delete(item.chave); else opened.add(item.chave); render(); };
  const late = item.prazo && item.prazo < app.estado?.hoje, action = (label, marca) => h("button", { class: "botao pequeno", type: "button", onclick: () => markDecision(item, marca) }, label);
  const local = item.origem === "entrega", card = local && item.tarefa_titulo ? `@${item.numero} ${item.tarefa_titulo}` : name;
  return h("li", { class: "caixa decisao" + (item.marca ? " marcada" : "") + (open ? " aberta" : ""), ...frontCard(item.frente) },
    h("button", { class: "decisao-corpo", type: "button", "aria-expanded": String(open), "data-focus": "decisao" + item.chave,
      title: open ? "Recolher" : "Ver o texto inteiro", onclick: toggle },
      item.frente ? frontTag(item.frente, item.chat && !local ? name : null) : null, item.frente && item.chat && !(local && item.tarefa_titulo) ? null : h("small", {}, card), item.coordenador && item.coordenador !== "sem coordenador" ? h("small", {}, "Responde: " + item.coordenador) : null, h("strong", {}, open ? item.texto : item.resumo),
      item.recomendacao ? h("span", {}, item.recomendacao) : null),
    h("div", { class: "decisao-datas" }, item.em ? h("small", {}, (local ? "Terminado em " : "Criada em ") + when(item.em)) : null,
      item.prazo ? h("small", { class: late ? "atrasado" : null }, `Prazo ${fmtDate(item.prazo)}${late ? " · atrasado" : ""}`) : null),
    h("div", { class: "decisao-acoes" },
      item.link ? h("a", { class: "botao pequeno", href: item.link, "aria-label": "Abrir o chat " + name }, "Abrir o chat")
        : item.chat ? h("button", { class: "botao pequeno", type: "button", "aria-label": "Abrir o chat " + name, onclick: (event) => openChat(item.chat, event.currentTarget) }, "Abrir o chat")
          : null,
      // Sem endereço do chat (pergunta de outro PC), o card é o caminho.
      !item.link && item.tarefa ? h("button", { class: "botao pequeno", type: "button", title: item.tarefa_titulo, onclick: () => openTask(item.tarefa) }, "Abrir o card") : null,
      item.marca ? action("Trazer de volta", null) : action("Deixar para depois", "depois"),
      open && !item.marca ? action("Já resolvi", "resolvida") : null));
}

// Clique no aviso do sistema: a decisão chega pelo endereço e abre uma vez só.
function openLinkedDecision() {
  const url = new URL(location.href), key = url.searchParams.get("decisao");
  if (key === null) return;
  url.searchParams.delete("decisao");
  history.replaceState(null, "", url);
  if (!key) return;
  if (!app.decisoes.itens.some((item) => item.chave === key)) { announce("Essa decisão já não espera por você."); return; }
  (app.decisoesTexto = app.decisoesTexto || new Set()).add(key);
  app.decisoesAbrir = key;
}

function focusDecision(key) {
  setTimeout(() => {
    const card = document.querySelector(`[data-focus="decisao${key}"]`);
    card?.scrollIntoView({ block: "center" });
    card?.focus({ preventScroll: true });
  }, 100);
}

async function renderDecisions() {
  if (!app.decisoes) await loadDecisions();
  openLinkedDecision();
  const { itens, erro } = app.decisoes;
  const found = (item, text) => !text || [item.nome, item.texto, item.recomendacao, item.tarefa_titulo, item.numero ? "@" + item.numero : ""].join(" ").toLowerCase().includes(text);
  const wanted = itens.find((item) => item.chave === app.decisoesAbrir);
  // A busca ligada não esconde a decisão pedida.
  if (wanted && !found(wanted, (app.busca || "").trim().toLowerCase())) app.busca = document.getElementById("filtro").value = "";
  const text = (app.busca || "").trim().toLowerCase(), items = itens.filter((item) => found(item, text));
  // A que veio por "Ver em Decisões" ou pelo aviso, se for de outro chat, abre com a linha deles.
  if (wanted && !fromTeam(wanted)) app.decisoesGrupo = "outros";
  if (wanted) focusDecision(wanted.chave);
  app.decisoesAbrir = null;
  const open = items.filter((item) => !item.marca), from = (origin) => open.filter((item) => item.origem === origin);
  const asked = openDecisions().filter((item) => items.includes(item)), now = asked.filter(fromTeam), others = asked.filter((item) => !fromTeam(item)), local = from("entrega"), later = items.filter((item) => item.marca === "depois");
  const groups = [["fila", "Da fila", from("fila")], ["resolvidas", "Já resolvi", items.filter((item) => item.marca === "resolvida")], ["outros", "Outros chats", others]].filter(([, , list]) => list.length);
  const cards = (list) => h("ul", { class: "decisoes" }, list.map(decisionCard));
  const section = (title, note, list) => list.length ? h("section", { class: "decisoes-secao", "aria-label": title },
    h("header", {}, h("h2", {}, title), h("span", { class: "contador" }, list.length), note ? h("p", {}, note) : null), cards(list)) : null;
  app.contagem = now.length;
  return h("section", { "aria-label": "Decisões" },
    erro ? h("p", { class: "aviso erro", role: "alert" }, "Não foi possível atualizar: " + erro) : null,
    readNote(app.decisoes, "decisoes-lido"),
    now.length ? cards(now) : emptyState(text ? "Nenhuma decisão com esse filtro" : others.length ? "Nenhuma decisão esperando você" : "Nada espera por você", "Quando um chat ou card precisar de uma decisão sua, ela aparece aqui."),
    section("Deixadas para depois", null, later),
    app.decisoes.conferindo ? h("p", { class: "vazio", role: "status" }, "Conferindo entregas") : null,
    section("Trabalhos locais", "Código que um agente terminou e que ainda não entrou na branch principal.", local),
    groups.length ? h("div", { class: "decisoes-outras" }, groups.map(([key, label, list]) => h("button", { class: "botao pequeno", type: "button", "aria-expanded": String(app.decisoesGrupo === key),
      "data-focus": "grupo" + key, onclick: () => { app.decisoesGrupo = app.decisoesGrupo === key ? null : key; render(); } }, `${label}: ${list.length}`))) : null,
    groups.filter(([key]) => key === app.decisoesGrupo).map(([, , list]) => cards(list)));
}

// Menções `@N` a tarefas existentes viram botões que abrem o card; o resto do texto fica igual.
function linkTaskMentions(root) {
  const byNumber = new Map((app.estado?.tarefas || []).map((task) => [String(task.numero), task]));
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const found = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (/@\d+/.test(node.nodeValue) && !node.parentElement.closest("code, pre, button, a")) found.push(node);
  }
  for (const node of found) {
    const parts = node.nodeValue.split(/(@\d+)/);
    node.replaceWith(...parts.filter(Boolean).map((part) => {
      const task = /^@\d+$/.test(part) && byNumber.get(part.slice(1));
      return task ? h("button", { class: "link", type: "button", title: "Abrir " + task.titulo, onclick: () => openTask(task.id) }, part) : part;
    }));
  }
  return root;
}

function boardContextControl() {
  const current = boardContext();
  return BOARD_CONTEXTS.map(([key, label]) => h("button", { type: "button", class: "contexto-opcao",
    "aria-pressed": String(key === current),
    onclick: () => { setPref("quadro.contexto", key); render(); } }, label));
}

function savedFilterChips() {
  const current = currentBoardFilter();
  return savedBoardFilters().map((saved) => h("span", { class: "filtro-salvo" + (sameBoardFilter(saved, current) ? " ativo" : "") },
    h("button", { type: "button", class: "filtro-salvo-aplicar", title: sameBoardFilter(saved, current) ? `Desativar o filtro ${saved.nome}` : `Aplicar o filtro ${saved.nome}`,
      "aria-pressed": String(sameBoardFilter(saved, current)), onclick: () => toggleSavedBoardFilter(saved) }, icon("filtro"), saved.nome),
    h("button", { type: "button", class: "filtro-salvo-excluir", title: `Excluir o filtro ${saved.nome}`,
      "aria-label": `Excluir o filtro ${saved.nome}`, onclick: () => removeSavedBoardFilter(saved.nome) }, "×")));
}

function saveFilterForm() {
  const input = h("input", { type: "text", name: "nome", maxlength: "40", placeholder: "Nome do filtro", "aria-label": "Nome do filtro salvo",
    value: app.filtroNome ?? (savedBoardFilters().find((saved) => sameBoardFilter(saved, currentBoardFilter()))?.nome || ""),
    oninput: (event) => { app.filtroNome = event.target.value; } });
  return h("form", { class: "salvar-filtro", onsubmit: async (event) => {
    event.preventDefault();
    if (await saveBoardFilter(input.value)) { app.filtroNome = null; render(); } else input.focus();
  } }, input, h("button", { type: "submit", class: "botao pequeno" }, "Salvar filtro"));
}

function hiddenBoardValues(filter) {
  try {
    const value = JSON.parse(pref("quadro." + filter, BOARD_FILTER_DEFAULTS[filter]));
    return new Set(Array.isArray(value) ? value.filter((id) => typeof id === "string") : []);
  } catch {
    return new Set();
  }
}

// Código no card do quadro: o primeiro clique filtra pela busca (que inclui as filhas) e o segundo a limpa.
function boardCodeAction(task, className, code, content) {
  const active = (app.busca || "").trim().toLowerCase() === String(code).toLowerCase();
  const button = boardHideAction(className, active ? `Remover filtro ${code}` : `Filtrar ${code} com as filhas`,
    () => searchBoard(active ? "" : code), content, "ocultas", task.id);
  button.setAttribute("aria-pressed", String(active));
  return button;
}

// Menu suspenso de um botão do card, na posição do clique ou abaixo do botão.
function openCardMenu(button, position, className, ...content) {
  document.getElementById("menu-codigo-tarefa")?.remove();
  const menu = h("div", { id: "menu-codigo-tarefa", class: "menu-codigo-tarefa " + className, popover: "auto" }, content);
  menu.addEventListener("toggle", (toggle) => { if (toggle.newState === "closed") menu.remove(); });
  // A tecla de menu ainda dispara contextmenu ao ser solta, já com o foco na lista.
  menu.addEventListener("contextmenu", (event) => event.preventDefault());
  document.body.append(menu);
  menu.showPopover({ source: button });
  const anchor = button.getBoundingClientRect();
  const x = position.clientX || anchor.left, y = position.clientY || anchor.bottom;
  menu.style.left = `${Math.max(0, Math.min(x, window.innerWidth - menu.offsetWidth - 4))}px`;
  menu.style.top = `${Math.max(0, Math.min(y, window.innerHeight - menu.offsetHeight - 4))}px`;
  menu.querySelector("button")?.focus();
  return menu;
}

function boardHideAction(className, title, action, content, filter, value) {
  const button = boardCardAction(className, title, action, content);
  const openMenu = (event) => {
    event.preventDefault();
    event.stopPropagation();
    const hide = h("button", { type: "button", class: "botao", onclick: () => {
      const hidden = hiddenBoardValues(filter);
      hidden.add(value);
      menu.remove();
      applyBoardFilter(filter, JSON.stringify([...hidden]));
      document.querySelector(".quadro-ocultas summary")?.focus();
    } }, "Ocultar");
    const menu = openCardMenu(button, event, "", hide);
  };
  button.addEventListener("contextmenu", openMenu);
  button.addEventListener("keydown", (event) => {
    if (isMenuKey(event)) openMenu(event);
  });
  return button;
}

function isMenuKey(event) {
  return event.key === "ContextMenu" || (event.shiftKey && event.key === "F10");
}

// No modo Editar, o clique direito num card do quadro lista as colunas, inclusive as que não aparecem na tela.
// Escolher move o card no rascunho, como ao arrastar.
function openStatusMenu(event) {
  const node = app.editando ? event.target.closest(".card") : null, id = node?.dataset.id;
  if (!node) return;
  const state = effectiveState();
  const task = state.tarefas.find((t) => t.id === id);
  if (!task || task.tipo === "pergunta") return;
  event.preventDefault();
  if (app.salvando) return;
  const current = task.coluna;
  const choose = async (columnId) => {
    menu.hidePopover();  // devolve o foco ao card
    if (await moveCard(id, columnId)) document.querySelector(`.card[data-id="${id}"]`)?.focus({ preventScroll: true });
  };
  node.focus({ preventScroll: true });
  const menu = openCardMenu(node, event, "menu-assunto", state.colunas.map((column) =>
    h("button", { type: "button", class: "botao", role: "menuitemradio", "aria-checked": String(column.id === current),
      onclick: () => choose(column.id) }, column.id === current ? icon("check") : null, column.nome)));
  menu.setAttribute("role", "menu");
  menu.setAttribute("aria-label", "Mover para a coluna");
  const options = [...menu.querySelectorAll("button")];
  menu.addEventListener("keydown", (e) => {
    const index = options.indexOf(document.activeElement), last = options.length - 1;
    const next = { ArrowDown: index < last ? index + 1 : 0, ArrowUp: index > 0 ? index - 1 : last, Home: 0, End: last }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    options[next].focus();
  });
  menu.querySelector('[aria-checked="true"]')?.focus();
}

function hiddenBoardSelect(tasks, repositories) {
  const hidden = hiddenBoardValues("ocultas");
  const hiddenRepositories = hiddenBoardValues("repositoriosOcultos");
  const count = hidden.size + hiddenRepositories.size;
  const byId = new Map(tasks.map((task) => [task.id, task]));
  const choices = [...tasks].sort((a, b) => Number(b.nivel === "epico") - Number(a.nivel === "epico")
    || a.titulo.localeCompare(b.titulo, "pt-BR"));
  const normalize = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  // Alterar um item re-renderiza o quadro; o popover reabre na mesma rolagem e busca.
  const keepOpen = () => { app.ocultasAberto = true; app.ocultasRolagem = list.scrollTop; };
  const toggle = (filter, selected, id) => {
    keepOpen();
    if (selected.has(id)) selected.delete(id);
    else selected.add(id);
    applyBoardFilter(filter, JSON.stringify([...selected]));
  };
  const showAll = () => {
    keepOpen();
    setPref("quadro.ocultas", "[]");
    applyBoardFilter("repositoriosOcultos", "[]");
  };
  const repoParts = (repo) => { const i = repo.indexOf("/"); return i < 0 ? ["", repo] : [repo.slice(0, i), repo.slice(i + 1)]; };

  const chip = (filter, selected, id, ...content) => h("button", { class: "quadro-ocultas-chip", type: "button",
    title: "Mostrar no quadro", "data-focus": `chip:${filter}:${id}`, onclick: () => toggle(filter, selected, id) },
    content, icon("fechar"));
  const hiddenStrip = count ? h("div", { class: "quadro-ocultas-ativos", "aria-label": "Ocultos agora" },
    [...hiddenRepositories].sort().map((repo) => chip("repositoriosOcultos", hiddenRepositories, repo, icon("repo"),
      h("span", {}, repoParts(repo)[1]))),
    [...hidden].map((id) => byId.get(id) || { id, titulo: id })
      .map((task) => chip("ocultas", hidden, task.id, task.nivel ? stateIcon(task) : null,
        h("span", { title: task.titulo }, task.numero ? `@${task.numero}` : task.titulo)))) : null;

  const repoOptions = [...new Set([...repositories, ...hiddenRepositories])].sort().map((repo) => {
    const [repoOwner, repoName] = repoParts(repo);
    const off = hiddenRepositories.has(repo);
    return { search: normalize(repo), node: h("button", { class: "quadro-ocultas-repo" + (off ? " oculto" : ""), type: "button",
      "aria-pressed": String(off), title: (off ? "Mostrar " : "Ocultar ") + repo, "data-focus": `repo:${repo}`,
      onclick: () => toggle("repositoriosOcultos", hiddenRepositories, repo) },
      icon(off ? "olho-fechado" : "repo"),
      h("span", { class: "quadro-ocultas-repo-nome" }, h("strong", {}, repoName), repoOwner ? h("small", {}, repoOwner) : null)) };
  });
  const taskOptions = choices.map((task) => {
    const off = hidden.has(task.id);
    const text = [task.numero ? `@${task.numero}` : task.codigo, task.titulo].filter(Boolean).join(" · ");
    return { search: normalize(text), node: h("button", { class: "quadro-ocultas-item" + (off ? " oculto" : ""), type: "button",
      "aria-pressed": String(off), title: (off ? "Mostrar: " : "Ocultar: ") + task.titulo, "data-focus": `tarefa:${task.id}`,
      onclick: () => toggle("ocultas", hidden, task.id) },
      stateIcon(task),
      task.numero || task.codigo ? h("span", { class: "quadro-ocultas-numero" }, task.numero ? `@${task.numero}` : task.codigo) : null,
      h("span", { class: "quadro-ocultas-titulo" }, task.titulo),
      h("span", { class: "quadro-ocultas-olho" }, icon(off ? "olho-fechado" : "olho"))) };
  });
  const section = (title, hiddenCount, options, cls) => {
    const node = h("section", { class: "quadro-ocultas-grupo" },
      h("h4", {}, title, hiddenCount ? h("span", {}, `${hiddenCount} oculto${hiddenCount > 1 ? "s" : ""}`) : null),
      h("div", { class: cls }, options.map(({ node: option }) => option)));
    return { node, rows: options };
  };
  const groups = [
    section("Repositórios", hiddenRepositories.size, repoOptions, "quadro-ocultas-repos"),
    section("Tarefas", hidden.size, taskOptions, "quadro-ocultas-tarefas"),
  ];
  const empty = h("p", { class: "quadro-ocultas-vazio", hidden: true }, "Nada encontrado para esta busca.");
  const list = h("div", { class: "quadro-ocultas-lista" }, groups.map(({ node }) => node), empty);
  const updateSearch = () => {
    const query = normalize((app.ocultasBusca || "").trim());
    for (const { node, rows } of groups) {
      for (const row of rows) row.node.hidden = !row.search.includes(query);
      node.hidden = rows.every((row) => row.node.hidden);
    }
    empty.hidden = groups.some(({ node }) => !node.hidden);
  };
  updateSearch();
  const search = h("input", { type: "search", id: "quadro-ocultas-busca", value: app.ocultasBusca || "", autocomplete: "off",
    placeholder: "Buscar tarefa ou repositório", "aria-label": "Buscar tarefa ou repositório",
    oninput: (event) => { app.ocultasBusca = event.target.value; updateSearch(); list.scrollTop = 0; } });
  closeHiddenOnOutside();
  return h("details", { class: "quadro-ocultas", open: app.ocultasAberto || null,
    ontoggle: (event) => {
      if (!event.currentTarget.isConnected) return;
      const opening = event.currentTarget.open && !app.ocultasAberto;
      app.ocultasAberto = event.currentTarget.open;
      if (app.ocultasAberto) list.scrollTop = app.ocultasRolagem || 0;
      if (opening) search.focus({ preventScroll: true });
    } },
    h("summary", { class: "botao" + (count ? " ativo filtro-ativo" : "") }, icon(count ? "olho-fechado" : "olho"),
      "Ocultos", count ? h("span", { class: "quadro-ocultas-contagem" }, String(count)) : null),
    h("div", { class: "quadro-ocultas-opcoes", role: "dialog", "aria-label": "Ocultar no quadro" },
      h("header", { class: "quadro-ocultas-topo" },
        h("div", {}, h("strong", {}, "Ocultar no quadro"),
          h("small", {}, count ? plural(count, "item oculto", "itens ocultos") : "Clique para esconder do quadro")),
        count ? h("button", { class: "link", type: "button", "data-focus": "ocultas-mostrar-todos", onclick: showAll }, "Mostrar todos") : null),
      hiddenStrip,
      h("label", { class: "filtro quadro-ocultas-busca" }, icon("busca"), search),
      list));
}

// Painel suspenso de filtros, alinhado ao botão "Filtros".
function setFiltersOpen(open, focus = false) {
  const bar = document.querySelector(".barra-filtro"), toggle = document.getElementById("alternar-filtros");
  if (!bar || !toggle) return;
  bar.classList.toggle("filtros-abertos", open);
  toggle.setAttribute("aria-expanded", String(open));
  const panel = document.getElementById("opcoes");
  if (open && panel) {  // alinha ao botão sem passar da borda direita da barra
    panel.style.setProperty("--filtros-esquerda", "0px");
    const left = Math.max(0, Math.min(toggle.offsetLeft, bar.clientWidth - panel.offsetWidth));
    panel.style.setProperty("--filtros-esquerda", left + "px");
  }
  if (!open) app.filtroNome = null;  // o nome digitado resiste à atualização da tela, não ao painel fechado
  if (!open && focus) toggle.focus();
}

// Fecha o painel de filtros com Esc ou clique fora; registrado uma única vez.
function closeFiltersOnOutside() {
  if (app.filtrosFechamento) return;
  app.filtrosFechamento = true;
  const isOpen = () => document.querySelector(".barra-filtro.filtros-abertos");
  document.addEventListener("pointerdown", (event) => {
    if (isOpen() && event.target.isConnected && !event.target.closest("#opcoes, #alternar-filtros, .menu-codigo-tarefa")) setFiltersOpen(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !isOpen() || document.querySelector(".quadro-ocultas[open]")) return;
    setFiltersOpen(false, true);
  });
}

// Fecha o popover de Ocultos com Esc ou clique fora; registrado uma única vez.
function closeHiddenOnOutside() {
  if (app.ocultasFechamento) return;
  app.ocultasFechamento = true;
  const close = (focus) => {
    const popover = document.querySelector(".quadro-ocultas[open]");
    if (!popover) return;
    app.ocultasAberto = false;
    popover.open = false;
    if (focus) popover.querySelector("summary")?.focus();
  };
  document.addEventListener("pointerdown", (event) => {
    if (event.target.isConnected && !event.target.closest(".quadro-ocultas")) close(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && document.activeElement?.closest(".quadro-ocultas")) {
      event.stopPropagation();
      close(true);
    }
  }, true);
}

function boardCardAction(className, title, action, ...content) {
  return h("button", { type: "button", class: className, title, "aria-label": title,
    onclick: (event) => { event.stopPropagation(); action(); },
    onkeydown: (event) => event.stopPropagation() }, ...content);
}

function applyBoardFilter(name, value) {
  setPref("quadro." + name, value);
  render();
}

function searchBoard(value) {
  clearTimeout(app.buscaTimer);
  app.busca = String(value);
  document.getElementById("filtro").value = app.busca;
  render();
}

// Endereços do repositório do YABook tratados como um só; a lista é a de repo_identity.py.
const YABOOK_ADDRESSES = ["ya-labs/YABook", "nicolasmacardoso/YABook"].map((address) => address.toLowerCase());

function taskRepositories(task) {
  return (task.issue || []).flatMap((ref) => {
    const issue = issueRef({ issue: [ref] });
    const repository = issue?.url && issue.repository.toLowerCase();
    return repository ? [YABOOK_ADDRESSES.includes(repository) ? YABOOK_ADDRESSES[0] : repository] : [];
  });
}

function descendantIds(tasks, roots) {
  const children = new Map();
  for (const task of tasks) {
    if (!task.pai) continue;
    if (!children.has(task.pai)) children.set(task.pai, []);
    children.get(task.pai).push(task.id);
  }
  const pending = [...roots], ids = new Set(pending);
  for (const parent of pending) {
    for (const child of children.get(parent) || []) {
      if (ids.has(child)) continue;
      ids.add(child);
      pending.push(child);
    }
  }
  return ids;
}

function boardSearch(tasks) {
  const query = (app.busca || "").trim().toLowerCase();
  if (!query) return tasks;
  const matches = /^@\d+$/.test(query) ? tasks.filter((t) => `@${t.numero}` === query) : filtered(tasks, true);
  // `#n` mostra só os cards da issue: as filhas podem ter outro número.
  if (ISSUE_QUERY.test(query)) return matches;
  const ids = descendantIds(tasks, matches.map((task) => task.id));
  return tasks.filter((task) => ids.has(task.id));
}

// Filtro com valor diferente do padrão: destacado e contado no botão "Filtros".
function activeFilterClass(active) {
  return active ? "filtro-ativo" : null;
}

function boardSelect(name, label, options) {
  const selected = pref("quadro." + name, BOARD_FILTER_DEFAULTS[name]);
  return h("select", { "aria-label": label, class: activeFilterClass(selected !== BOARD_FILTER_DEFAULTS[name]),
    onchange: (event) => applyBoardFilter(name, event.target.value) },
    options.map(([value, title]) => h("option", { value, selected: selected === value }, title)));
}

let boardEdgeHandle;

// Borda do Quadro: esmaece só o lado em que há mais e, no lugar da barra de rolagem, um trilho mostra todas as
// colunas, com as visíveis acesas. O que flutuar sobre a borda informa a largura em --cobre-esq e --cobre-dir.
function boardEdge(board) {
  const GAP = 28, FADE = 56, READABLE = 140, SEGMENT = 100;
  const content = board.parentElement;
  content.classList.add("borda");  // antes de qualquer leitura: depois, o estilo de todos os cards seria calculado duas vezes
  const covers = (side) => parseFloat(getComputedStyle(content).getPropertyValue("--cobre-" + side)) || 0;
  // Leva a coluna para a primeira posição legível.
  const go = (column) => {
    const target = board.getBoundingClientRect().left + covers("esq") + GAP;
    column.node.tabIndex = -1;
    column.node.focus({ preventScroll: true });
    board.scrollBy({ left: column.node.getBoundingClientRect().left - target,
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
  };
  const columns = [...board.children].map((node) => {
    const name = node.querySelector("header .nome").textContent;
    const count = node.querySelector("header .contador")?.textContent || "";
    const dot = getComputedStyle(node.querySelector("header .status"));
    const color = dot.backgroundColor !== "rgba(0, 0, 0, 0)" ? dot.backgroundColor : dot.borderColor;
    const column = { node, name, state: "" };
    column.button = h("button", { class: "borda-seg", type: "button", title: `Ir para ${name}`,
      "aria-label": `Ir para ${name}${count ? ` (${count})` : ""}`, onclick: () => go(column) },
      h("i", { class: "borda-ponto", style: color ? `background:${color}` : null }),
      h("span", { class: "borda-nome" }, name), count ? h("span", { class: "borda-conta" }, count) : null);
    return column;
  });
  const next = {};  // a primeira coluna fora de cada lado
  const ends = Object.fromEntries(["antes", "depois"].map((side) =>
    [side, h("button", { class: "borda-ponta " + side, type: "button", onclick: () => next[side] && go(next[side]) })]));
  const track = h("div", { class: "borda-faixa" }, columns.map((column) => column.button));
  const nav = h("nav", { class: "borda-aviso", "aria-label": "Colunas do Quadro" }, ends.antes, track, ends.depois);
  board.after(nav);
  // Arrastar o trilho rola como a barra de rolagem rolava; um clique sem arrasto vai para a coluna.
  let from = null, dragged = false;
  const release = () => {  // a atualização que chegou durante o arrasto entra agora
    if (!app.draggingTrack) return;
    app.draggingTrack = false;
    if (app.renderHeld) { app.renderHeld = false; render(true); }
  };
  track.addEventListener("pointerdown", (e) => { if (e.button === 0) { from = e.clientX; dragged = false; } });
  track.addEventListener("pointermove", (e) => {
    if (from === null || !(e.buttons & 1)) { from = null; release(); return; }
    if (!dragged && Math.abs(e.clientX - from) < 5) return;
    if (!dragged) { dragged = app.draggingTrack = true; track.setPointerCapture(e.pointerId); track.classList.add("arrastando"); }
    const bounds = track.getBoundingClientRect();
    board.scrollLeft = (e.clientX - bounds.left) / bounds.width * board.scrollWidth - board.clientWidth / 2;
  });
  const drop = () => { from = null; track.classList.remove("arrastando"); setTimeout(() => { dragged = false; }, 0); release(); };
  track.addEventListener("pointerup", drop);
  track.addEventListener("pointercancel", drop);
  track.addEventListener("lostpointercapture", drop);
  track.addEventListener("click", (e) => { if (dragged) { e.stopImmediatePropagation(); e.preventDefault(); } }, true);
  track.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    const at = columns.findIndex((column) => column.button === document.activeElement);
    if (!step || at < 0) return;
    e.preventDefault();
    columns[Math.min(columns.length - 1, Math.max(0, at + step))].button.focus();
  });

  let drawn = "";
  const measure = () => {
    const overflows = board.scrollWidth - covers("esq") - covers("dir") > board.clientWidth + 1;
    nav.hidden = !overflows;
    board.style.setProperty("--esm-e", board.scrollLeft > 2 ? FADE + "px" : "0px");
    board.style.setProperty("--esm-d", board.scrollLeft < board.scrollWidth - board.clientWidth - 2 ? FADE + "px" : "0px");
    const bounds = board.getBoundingClientRect();
    const start = bounds.left + covers("esq"), end = bounds.left + board.clientWidth - covers("dir");
    for (const column of columns) {
      const box = column.node.getBoundingClientRect();
      const seen = Math.min(box.right, end) - Math.max(box.left, start);
      column.state = seen >= Math.min(box.width * .75, READABLE) ? "" : box.left + box.width / 2 < (start + end) / 2 ? "antes" : "depois";
      column.button.classList.toggle("vista", !column.state);
      if (column.state) column.button.removeAttribute("aria-current"); else column.button.setAttribute("aria-current", "true");
    }
    if (!overflows) return;
    // Sem largura para os nomes, o trilho fica só com os pontos e as pontas dizem o nome da coluna vizinha.
    const narrow = nav.clientWidth < columns.length * SEGMENT;
    const state = narrow + columns.map((column) => column.state || "-").join(",");
    if (state === drawn) return;  // refazer as pontas a cada quadro de rolagem atrasa o Quadro cheio
    drawn = state;
    nav.classList.toggle("curto", narrow);
    for (const side of ["antes", "depois"]) {
      const hidden = columns.filter((column) => column.state === side), count = hidden.length, button = ends[side];
      next[side] = side === "antes" ? hidden[count - 1] : hidden[0];
      const label = !count ? "" : narrow ? next[side].name : String(count);
      const parts = !count ? [] : [h("span", { class: "borda-nome" }, label),
        h("span", { class: "borda-conta" }, narrow && count > 1 ? " +" + (count - 1) : "")];
      const arrow = h("span", { class: "borda-seta", "aria-hidden": "true" }, side === "antes" ? "‹" : "›");
      button.replaceChildren(...(!count ? [] : side === "antes" ? [arrow, ...parts] : [...parts, arrow]));
      button.disabled = !count;
      button.title = count ? `${count} ${count === 1 ? "coluna" : "colunas"} ${side}: ${hidden.map((column) => column.name).join(", ")}` : "";
      button.setAttribute("aria-label", count ? `${button.title}. Ir para ${next[side].name}` : `Nada ${side}`);
    }
  };
  // Sobre uma coluna longa o navegador rola a lista, não o Quadro: perto da beira, o Quadro anda por aqui.
  const pull = (e) => {
    if (!app.dragId) return;
    const bounds = board.getBoundingClientRect();
    if (e.clientX > bounds.right - FADE) board.scrollLeft += 20;
    else if (e.clientX < bounds.left + FADE) board.scrollLeft -= 20;
  };
  board.addEventListener("dragover", pull);
  board.addEventListener("dragenter", pull);  // oscilando entre dois cards, o `dragover` não chega a vir
  // O foco que vem do Tab não pode ficar sob o esmaecido: o navegador não rola o que já está à vista, o `scrollIntoView` sim.
  // O foco que o código devolve (atualização, Esc) não rola: a pessoa fica onde deixou o Quadro.
  let tabbing = false;
  const tab = (e) => {
    if (e.key !== "Tab") return;
    tabbing = true;
    setTimeout(() => { tabbing = false; });  // o foco muda ainda dentro da tecla
  };
  document.addEventListener("keydown", tab, true);
  const reveal = (e) => { if (tabbing) e.target.scrollIntoView({ block: "nearest", inline: "nearest" }); };
  board.addEventListener("focusin", reveal);
  let frame = 0;
  const ask = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; measure(); }); };
  board.addEventListener("scroll", ask, { passive: true });
  const observer = new ResizeObserver(ask);
  observer.observe(board);
  for (const column of columns) observer.observe(column.node);
  measure();
  return { disconnect() {
    observer.disconnect();
    cancelAnimationFrame(frame);
    board.removeEventListener("scroll", ask);
    board.removeEventListener("dragover", pull);
    board.removeEventListener("dragenter", pull);
    document.removeEventListener("keydown", tab, true);
    board.removeEventListener("focusin", reveal);
    release();
    nav.remove();
    content.classList.remove("borda");
  } };
}

// `#n` na busca é o número inteiro da issue, em qualquer repositório.
const ISSUE_QUERY = /^#\d+$/;

function filtered(tasks, includeBoardCodes = false) {
  const text = (app.busca || "").trim().toLowerCase();
  if (!text) return tasks;
  if (ISSUE_QUERY.test(text)) {
    return tasks.filter((t) => (t.issue || []).some((ref) => "#" + issueRef({ issue: [ref] }).number === text));
  }
  return tasks.filter((t) => [t.numero ? "@" + t.numero : "", t.titulo, t.codigo, t.id, t.proximo_passo,
    (t.issue || []).join(" "), ...(includeBoardCodes ? [t.demanda, t.projeto] : [])].join(" ").toLowerCase().includes(text));
}

function titleLink(task) {
  return h("button", { class: "link titulo", type: "button", title: task.titulo, onclick: () => openTask(task.id) }, task.titulo);
}

function sheetTask(row, tasks = []) {
  if (!row.codigo || !["demanda", "projeto", "especificacao"].includes(row.tipo)) return null;
  const matches = (task) => {
    const code = row.tipo === "especificacao" ? task.codigo ?? task.demanda ?? task.projeto : task[row.tipo];
    return task.tipo !== "pergunta" && (row.tipo !== "especificacao" || task.tipo === "especificacao")
      && String(code ?? "") === String(row.codigo);
  };
  const index = new Map(tasks.map((task) => [task.id, task]));
  const owners = new Map();
  for (const id of row.tarefas || []) {
    const seen = new Set();
    let task = index.get(id), owner = null;
    while (task && !seen.has(task.id)) {
      seen.add(task.id);
      if (matches(task)) owner = task;
      task = index.get(task.pai);
    }
    if (owner) owners.set(owner.id, owner);
  }
  // Linhas antigas podem não trazer as tarefas: só aceita um dono inequívoco.
  if (!owners.size) {
    const candidates = tasks.filter(matches);
    const typed = candidates.filter((task) => task.tipo === row.tipo);
    for (const task of typed.length ? typed : candidates) owners.set(task.id, task);
  }
  return owners.size === 1 ? owners.values().next().value : null;
}

// Durações padronizadas: "4h 45min", "1h 02min", "45min". O resumo arredonda ao minuto;
// o detalhe (recordedTime) mantém os segundos: "42min 30s", "1h 02min 30s".
function summaryTime(value) {
  if (value === undefined || value === null) return "—";
  const minutes = Math.round(value * 60), whole = Math.floor(minutes / 60), rest = minutes % 60;
  return whole ? `${whole}h ${String(rest).padStart(2, "0")}min` : `${rest}min`;
}

// Extras exibem o registrado: capturado nas janelas + informado à mão (task log), com recuo para respostas antigas.
function extraRecorded(extra) {
  return extra.registrado ?? (extra.capturado || 0) + (extra.informado || 0);
}

function extraDetail(extra) {
  return extra.informado ? `${recordedTime(extra.capturado || 0)} capturado + ${recordedTime(extra.informado)} informado` : null;
}

function recordedTime(value) {
  if (value === undefined || value === null) return "—";
  const seconds = Math.round(value * 3600), whole = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds % 3600 / 60), rest = seconds % 60;
  const parts = whole ? [whole + "h", String(minutes).padStart(2, "0") + "min"] : [minutes + "min"];
  if (rest) parts.push(String(rest).padStart(2, "0") + "s");
  return parts.join(" ");
}

function row(task) {
  return h("div", { class: "linha-caixa" }, stateIcon(task), titleLink(task),
    h("span", { class: "selo neutro" }, h("span", { class: `status papel-${task.papel}` }), columnName(task.coluna)));
}

function progress(epic) {
  const pct = epic.historias ? Math.round((100 * epic.concluidas) / epic.historias) : 0;
  return h("div", { class: "progresso", title: `${epic.concluidas} de ${epic.historias} concluídas` },
    h("div", { class: "barra" }, h("i", { style: `width:${pct}%` })),
    h("span", {}, `${epic.concluidas}/${epic.historias}`));
}

// Tela Documentos (#974): lê as páginas do Docs deste computador, sem editar. A lista vem sem texto; o texto, só da página aberta.
// O que a pessoa abre e fixa fica neste navegador, só com caminho e data.
const DOC_NAMES = { aprender: "Para aprender", desenvolvimento: "Desenvolvedor", organizacao: "Organização", "": "Mapa geral" };
const DOC_ICONS = { agentes: "usuario", desenvolvimento: "laptop", design: "camadas", "fluxo-git": "relacoes", ia: "hoje", ideias: "bandeira",
  memoria: "salvar", metricas: "grafico", organizacao: "lista", plugin: "corrente", produto: "alvo", tasks: "tarefa" };
const DOC_FRESH = 30000, DAY_MS = 86400000;

const docPlain = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const docSlug = (text) => docPlain(text.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")).replace(/[^\w\s-]/g, "").trim().replace(/\s/g, "-");
const docArea = (path) => path.includes("/") ? path.split("/")[0] : "";
const docRecord = (path) => /\/registros\//.test(path);
// A data no fim do título repete a data da página.
const docShort = (title) => title.replace(/\s*[(,—]\s*(?:[^()]*?,\s*)?\d{1,2}\/\d{1,2}(?:\/\d{4})?\)?$/, "") || title;
const docHref = (path, section) => "#documentos/pagina/" + encodeURIComponent(path) + (section ? "/" + encodeURIComponent(section) : "");

function docRoute() {
  try {
    const [, type, target, section] = location.hash.slice(1).split("/").map(decodeURIComponent);
    return ["pagina", "area"].includes(type) && target ? { type, target, section } : {};
  } catch (error) { return {}; }  // endereço digitado com % solto
}

// Assunto da página, pelo nome do arquivo e pelo título: os mesmos grupos, na mesma ordem, em toda área.
const DOC_REST = "Outros", DOC_GROUPS = ["Papéis e regras", "Trabalho e chamados", "Planos", "Estudos", "Testes e custos", "Anotações"];
function docGroup({ caminho, titulo, grupo }) {
  if (grupo) return grupo;  // escolhido no índice do Docs
  const name = docPlain(caminho.slice(caminho.indexOf("/") + 1).replace(/\.md$/i, "").replace(/README$/, "")), title = docPlain(titulo);
  if (/(^|\/)(rascunho|ideia-|registro|recado|relatorio|resumo|noite|conversa-de|caderno|feedback)|hipotese|observador|reuniao|reunioes/.test(name)) return "Anotações";
  if (/(^|-)(trabalho|chamados?|central)(-|$)/.test(name) && !/^(plano|proposta|site|teste)/.test(name)) return "Trabalho e chamados";
  if (/^(papel|papeis|regra|comportamento|cadastro|equipe|orquestrador|estrutura)/.test(name)) return "Papéis e regras";
  if (/^plano\b/.test(title) || /^(plano|proposta|fila|semana|segunda|roteiro|planejamento|versao|checklist|pendencia|organizar|ajuste)/.test(name)) return "Planos";
  if (/^(teste|prova|gasto|custo|placar|resultado|eficiencia|falha|entrega|por-que)/.test(name)) return "Testes e custos";
  if (/estudo|pesquisa|analise|levantamento|referencia|critic|tendencia|leitura|parecer|revisao|sugest|expansao/.test(name)) return "Estudos";
  return DOC_REST;
}
// Páginas de uma área só. Os grupos do índice do Docs vêm antes, na ordem dele; "Outros" fecha. Em cada um, o que mudou há menos tempo vem primeiro.
function docGroups(pages) {
  const names = new Set([...(app.docs.lista.grupos?.[docArea(pages[0]?.caminho || "")] || []), ...DOC_GROUPS]);
  names.delete(DOC_REST);
  return [...names, DOC_REST].map((group) => [group, pages.filter((page) => docGroup(page) === group).sort((a, b) => b.alterada - a.alterada)])
    .filter(([, list]) => list.length);
}

// Frente da área: a de mesmo nome da pasta. A cor vem dela, sempre junto do nome; área sem frente fica neutra.
function docFront(area) {
  const fronts = app.docs.lista?.frentes || {};
  return fronts[area] || (DOC_NAMES[area] && fronts[docSlug(DOC_NAMES[area])]) || null;
}
const docColor = (area) => { const front = docFront(area); return front ? frontColor(front) : {}; };
function docAreaName(area) {
  const name = area.replace(/-/g, " ");
  return DOC_NAMES[area] ?? docFront(area)?.nome.replace(/^\+/, "") ?? name[0].toUpperCase() + name.slice(1);
}
const docAreaTag = (area, rest) => [h("b", { class: "doc-cor", ...docColor(area) }, docAreaName(area)), rest || null];
// O título escolhido no índice do Docs vale no lugar do da página.
const docTitle = (page) => page.nome || (/^[^/]+\/README\.md$/.test(page.caminho) ? "Início de " + docAreaName(docArea(page.caminho)) : page.titulo);

// Uso neste navegador, por caminho: quando abriu, quando fixou e a data da mudança que a pessoa já viu.
function docUse() {
  try {
    const saved = JSON.parse(pref("documentos.uso", "null"));
    return { abertas: saved?.abertas || {}, fixas: saved?.fixas || {}, vistas: saved?.vistas || {} };
  } catch (error) { return { abertas: {}, fixas: {}, vistas: {} }; }
}
const saveDocUse = (use) => setPref("documentos.uso", JSON.stringify(use));

// Só depois de o texto aparecer a mudança conta como vista.
function docSeen({ caminho, alterada }) {
  const use = docUse();
  if (use.vistas[caminho] === alterada) return;
  use.vistas[caminho] = alterada;
  saveDocUse(use);
}

function docOpened(path) {
  const use = docUse();
  use.abertas[path] = [...(use.abertas[path] || []), Date.now()].slice(-30);
  saveDocUse(use);
}

function docPin(path) {
  const use = docUse();
  if (use.fixas[path]) delete use.fixas[path];
  else use.fixas[path] = Date.now();
  saveDocUse(use);
  app.docs.versao += 1;
  render();
}

const docDay = () => new Date().toDateString();
function docWhen(ms) {
  const date = new Date(ms), midnight = new Date();
  midnight.setHours(0, 0, 0, 0);
  const days = Math.ceil((midnight - ms) / DAY_MS);
  if (days <= 0) return "hoje, " + date.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  return days === 1 ? "ontem" : days < 7 ? `há ${days} dias` : date.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
}

// Abrir uma página encerra a busca, também quando ela é a que já estava aberta por trás dos resultados.
function docLink(href, attrs, ...content) {
  return h("a", { href, ...attrs, onclick: () => { if (app.busca) clearDocSearch(); if (href === location.hash) { app.docs.rota = null; render(); } } }, content);
}

function clearDocSearch() {
  clearTimeout(app.buscaTimer);
  app.busca = document.getElementById("filtro").value = "";
}

function docPinButton(page, text) {
  const on = !!docUse().fixas[page.caminho];
  return h("button", { type: "button", class: "doc-fixar" + (text ? " botao" : ""), "aria-pressed": String(on), title: on ? "Soltar" : "Fixar no topo",
    "aria-label": (on ? "Soltar " : "Fixar ") + docTitle(page), "data-focus": "fixar:" + page.caminho, onclick: () => docPin(page.caminho) },
    icon("fixar"), text ? (on ? "Fixado" : "Fixar") : null);
}

function docCard(page, detail, excerpt, mark) {
  return h("article", { class: "doc-cartao" }, docLink(docHref(page.caminho, excerpt?.section), { class: "doc-abrir" }, h("strong", {}, docMarked(docShort(docTitle(page)), mark))),
    excerpt?.node || null, h("footer", {}, h("span", {}, detail), docPinButton(page)));
}

function docBlock(title, cards, extra) {
  return cards.length ? h("section", { class: "doc-bloco" }, h("h2", {}, title), h("div", { class: "doc-grade" }, cards), extra || null) : null;
}

function docHome(pages) {
  const use = docUse(), byPath = new Map(pages.map((page) => [page.caminho, page]));
  const known = (entries) => Object.keys(entries).filter((path) => byPath.has(path));
  const last = (path) => use.abertas[path].at(-1), count = (path) => use.abertas[path].length;
  const pinned = known(use.fixas).sort((a, b) => use.fixas[b] - use.fixas[a]), opened = known(use.abertas).filter((path) => !pinned.includes(path));
  const often = opened.filter((path) => count(path) > 1).sort((a, b) => count(b) - count(a) || last(b) - last(a)).slice(0, 4);
  const recent = opened.filter((path) => !often.includes(path)).sort((a, b) => last(b) - last(a)).slice(0, 4);
  const item = (rest) => (path) => docCard(byPath.get(path), docAreaTag(docArea(path), rest?.(path)));
  const areas = [...new Set(pages.map((page) => docArea(page.caminho)))].filter(Boolean)
    .sort((a, b) => docAreaName(a).localeCompare(docAreaName(b), "pt-BR"));
  return [
    docBlock("Fixados", pinned.map(item())),
    docBlock("Abro mais", often.map(item((path) => ` · ${count(path)} vezes`))),
    docBlock("Abertos há pouco", recent.map(item((path) => ` · ${docWhen(last(path))}`))),
    areas.length ? h("section", { class: "doc-bloco" }, h("h2", {}, "Áreas"), h("div", { class: "doc-grade" }, areas.map((area) => {
      const front = docFront(area);
      return docLink("#documentos/area/" + encodeURIComponent(area), { class: "doc-area", ...docColor(area) }, icon(DOC_ICONS[area] || "livro"),
        h("strong", {}, front?.numero ? h("b", { class: "doc-num" }, "%" + front.numero) : null, docAreaName(area)),
        h("span", {}, pages.filter((page) => docArea(page.caminho) === area).length + " pág."));
    }))) : null,
    docPending(byPath),
    docChanged(pages, use.vistas),
  ];
}

// Pontos em aberto dos planos e rascunhos, um cartão por página; o título e "ver os outros" levam à seção.
function docPending(byPath) {
  const items = (app.docs.lista.pendentes || []).filter((item) => byPath.has(item.caminho)), name = (path) => docAreaName(docArea(path));
  const paths = [...new Set(items.map((item) => item.caminho))].sort((a, b) => name(a).localeCompare(name(b), "pt-BR"));
  return paths.length ? h("section", { class: "doc-bloco" }, h("h2", {}, "Falta decidir"), h("div", { class: "doc-grade doc-achados" }, paths.map((path) => {
    const own = items.filter((item) => item.caminho === path), rest = own.length - DOC_POINTS;
    return h("article", { class: "doc-pendente" },
      h("header", {}, h("b", { class: "doc-cor", ...docColor(docArea(path)) }, name(path)), h("span", {}, `${own.length} ${own.length === 1 ? "ponto" : "pontos"}`)),
      docLink(docHref(path, docSlug(own[0].secao)), {}, docShort(docTitle(byPath.get(path)))),
      h("ul", {}, own.slice(0, DOC_POINTS).map((item) => h("li", {}, docMentions(item.texto)))),
      rest > 0 ? docLink(docHref(path, docSlug(own[DOC_POINTS].secao)), {}, rest === 1 ? "ver o outro" : `ver os outros ${rest}`) : null);
  }))) : null;
}

// Só o que a pessoa já abriu e mudou depois; abrir de novo tira daqui.
function docChanged(pages, seen) {
  const changed = pages.filter((page) => page.alterada > (seen[page.caminho] ?? Infinity)).sort((a, b) => b.alterada - a.alterada);
  const show = (page) => docCard(page, docAreaTag(docArea(page.caminho), ` · mudou ${docWhen(page.alterada * 1000)}`));
  return docBlock("Mudou desde que você abriu", changed.slice(0, 8).map(show), changed.length > 8 ? h("details", { class: "doc-registros" },
    h("summary", {}, docOthers(changed.length - 8)), h("div", { class: "doc-grade" }, changed.slice(8).map(show))) : null);
}
const DOC_POINTS = 3, DOC_OPEN = 12;
const docOthers = (count) => count === 1 ? "Ver a outra" : `Ver as outras ${count}`;

function docAreaPages(pages, area) {
  const first = (page) => page.caminho === area + "/README.md";
  return pages.filter((page) => docArea(page.caminho) === area).sort((a, b) => first(b) - first(a) || docTitle(a).localeCompare(docTitle(b), "pt-BR"));
}

// Início, plano e papel da área, quando existem, pelo nome do arquivo ou pelo título.
function docStart(pages, area) {
  const file = (page) => docPlain(page.caminho.slice(area.length + 1).replace(/\.md$/i, "")), name = docPlain(docAreaName(area));
  const plan = (page) => new RegExp(`^plano-(d[aeo]-)?${area.replace(/[^\w-]/g, "")}$`).test(file(page)) || [`plano da ${name}`, `plano do ${name}`, `plano de ${name}`].includes(docPlain(docShort(page.titulo)));
  const found = [["Início", (page) => page.caminho === area + "/README.md"], ["Plano", plan], ["Papel", (page) => /^(papel|papeis|comportamento)(-|$)/.test(file(page))]];
  return found.map(([label, test]) => [label, pages.filter(test).sort((a, b) => a.caminho.length - b.caminho.length)[0]]).filter(([, page]) => page);
}

function docRow(page, label) {
  return h("article", { class: "doc-linha" }, docLink(docHref(page.caminho), { class: "doc-abrir" }, label ? h("small", {}, label) : null, h("strong", {}, docShort(docTitle(page))),
    page.resumo ? h("span", {}, page.resumo) : null), h("time", {}, docWhen(page.alterada * 1000)), docPinButton(page));
}

// As páginas da área: `filter` vale para o título e o resumo; sem ele, cada grupo mostra só as primeiras.
function docAreaLists(pages, area, filter) {
  const words = docPlain(filter).split(/\s+/).filter(Boolean);
  const shown = pages.filter((page) => { const text = docPlain(docTitle(page) + " " + (page.resumo || "")); return words.every((word) => text.includes(word)); });
  if (!shown.length) return [h("p", { class: "vazio" }, "Nenhuma página com essas palavras nesta área.")];
  const start = words.length ? [] : docStart(shown, area), first = start.map(([, page]) => page);
  const current = shown.filter((page) => !docRecord(page.caminho) && !first.includes(page)), records = shown.filter((page) => docRecord(page.caminho));
  const grid = (list) => h("div", { class: "doc-lista" }, list.map((page) => docRow(page)));
  const limited = (list, name) => words.length || list.length <= DOC_OPEN ? grid(list) : [grid(list.slice(0, DOC_OPEN)),
    h("details", { class: "doc-registros" }, h("summary", { "aria-label": `${docOthers(list.length - DOC_OPEN)} de ${name}` }, docOthers(list.length - DOC_OPEN)), grid(list.slice(DOC_OPEN)))];
  const latest = (list) => [...list].sort((a, b) => b.alterada - a.alterada);
  return [
    start.length ? h("section", { class: "doc-bloco doc-grupo doc-comece" }, h("h2", {}, "Comece por aqui"), h("div", { class: "doc-lista" }, start.map(([label, page]) => docRow(page, label)))) : null,
    pref("documentos.ordem", "assunto") === "recentes" ? limited(latest(current), "Mudaram há pouco")
      : docGroups(current).map(([group, list]) => h("section", { class: "doc-bloco doc-grupo" }, h("h2", {}, group, h("small", {}, list.length)), limited(list, group))),
    records.length ? h("details", { class: "doc-registros", open: words.length > 0 }, h("summary", {}, `Registros com data (${records.length})`), grid(latest(records))) : null].flat().filter(Boolean);
}

function docAreaView(all, area) {
  const recent = pref("documentos.ordem", "assunto") === "recentes", pages = docAreaPages(all, area), docs = app.docs;
  if (docs.filtro?.area !== area) docs.filtro = { area, texto: "" };
  const lists = h("div", {}, docAreaLists(pages, area, docs.filtro.texto)), label = `Filtrar em ${docAreaName(area)}…`;
  const order = (text, value) => h("button", { type: "button", class: "contexto-opcao", "aria-pressed": String(recent === (value === "recentes")), "data-focus": "ordem-" + value,
    onclick: () => { setPref("documentos.ordem", value); app.docs.versao += 1; render(); } }, text);
  return [h("div", { class: "doc-barra" }, h("nav", { class: "doc-caminho", "aria-label": "Onde estou" }, docLink("#documentos", {}, "Documentos"), h("span", {}, "/"),
    h("strong", { class: "doc-cor", ...docColor(area) }, docAreaName(area))),
  h("input", { type: "text", class: "doc-filtro", placeholder: label, "aria-label": label, value: docs.filtro.texto, "data-focus": "filtro-area", autocomplete: "off",
    oninput: (event) => { docs.filtro.texto = event.target.value; lists.replaceChildren(...docAreaLists(pages, area, event.target.value)); } }),
  h("div", { class: "contexto", role: "group", "aria-label": "Ordem" }, order("Por assunto", "assunto"), order("Mudaram há pouco", "recentes"))), lists];
}

const docMarked = (text, mark) => mark ? text.split(mark).map((part, index) => index % 2 ? h("mark", {}, part) : part) : text;

function docResults(result, pages) {
  const byPath = new Map(pages.map((page) => [page.caminho, page]));
  if (!result.titulo.total && !result.texto.total) return h("p", { class: "vazio" }, "Nenhuma página com essas palavras.");
  const letters = { a: "[aáàâã]", e: "[eéê]", i: "[ií]", o: "[oóôõ]", u: "[uúü]", c: "[cç]" };
  const words = result.palavras.map((word) => [...word].map((char) => letters[char] || char.replace(/[^\p{L}\p{N}]/gu, "\\$&")).join(""));
  const mark = new RegExp(`(?<![\\p{L}\\p{N}])(${words.join("|")})`, "giu");
  const part = (title, { total, itens }, inTitle) => total ? h("section", { class: "doc-bloco" }, h("h2", {}, `${title} (${total})`),
    h("div", { class: "doc-grade doc-achados" }, itens.filter((item) => byPath.has(item.caminho)).map(({ caminho, trecho }) =>
      docCard(byPath.get(caminho), docAreaTag(docArea(caminho)), trecho && { section: inTitle ? "" : docSlug(trecho.secao),
        node: h("p", { class: "doc-trecho" }, docMarked(trecho.texto, mark)) }, mark))),
    total > itens.length ? h("p", { class: "vazio" }, `Mostrando ${itens.length}. Escreva mais uma palavra para achar melhor.`) : null) : null;
  return [part("No título", result.titulo, true), part("No texto", result.texto, false)];
}

// Enquanto uma página do Docs é montada, `markdownInline` entrega a ela os links e os cards citados.
let docText = null;
function withDocText(value, draw) {
  const before = docText;
  docText = value;
  try { return draw(); } finally { docText = before; }
}

// `@N` com a situação de agora no Tasks; número que não é de um card continua como texto.
function docMentions(text) {
  return text.split(/(?<![\p{L}\p{N}_.@/])@(\d+)(?![\p{L}\p{N}_])/u).map((part, index) => {
    if (index % 2 === 0) return part;
    const task = app.estado.tarefas.find((item) => item.numero === Number(part));
    return task ? docTask(task) : "@" + part;
  });
}

function docTask(task) {
  return h("button", { type: "button", class: "doc-card", "data-tarefa": task.id, title: task.titulo, onclick: () => openTask(task.id) }, "@" + task.numero, docTaskState(task));
}
const docTaskState = (task) => h("span", { class: "doc-card-situacao" }, h("span", { class: `status papel-${task.papel}` }), columnName(task.coluna));

// Só abre o que existe dentro do Docs. O resto aparece como texto, com o motivo.
function docInnerLink(content, href, from, paths) {
  if (/^https?:\/\//i.test(href)) return h("a", { href, target: "_blank", rel: "noopener noreferrer" }, content);
  const still = (reason) => h("span", { class: "doc-parado", title: reason }, content);
  const local = href.match(/^(?:file:\/+)?[a-z]:[\\/].*?YABook-docs-[\w.-]+[\\/](.*)$/i);
  if (local) href = "../".repeat(from.split("/").length - 1) + local[1].replace(/\\/g, "/");
  if (/^[a-z][a-z0-9+.-]*:|^[/\\]/i.test(href)) return still("Fica fora do Docs");
  let path, section;
  try { [path, section] = href.replace(/^<|>$/g, "").split("#").map(decodeURIComponent); } catch (error) { return still("Endereço inválido"); }
  const folders = from.split("/").slice(0, -1);
  for (const part of path.split("/")) {
    if (part === "..") { if (!folders.length) return still("Fica fora do Docs"); folders.pop(); } else if (part && part !== ".") folders.push(part);
  }
  let target = path ? folders.join("/") : from;
  const index = (target ? target + "/" : "") + "README.md";
  if (!paths.has(target) && paths.has(index)) target = index;
  return paths.has(target) ? docLink(docHref(target, section && docSlug(section)), {}, content)
    : still(/\.(?!md$)\w+$/i.test(target) ? "Este tipo de arquivo não abre nesta tela" : "Página não encontrada");
}

// Comentário sai, e a seção marcada à mão (<a id="...">) vira ponto de chegada; trecho de código fica como está. Nada é executado.
const DOC_HTML = /(^[ \t>]*(`{3,}|~{3,})[\s\S]*?(?:^[ \t>]*\2[^\n]*$|$(?![\s\S]))|`[^`\n]+`)|<!--[\s\S]*?-->|<a\s+(?:id|name)=["']([\w-]+)["']\s*>(?:<\/a>)?/gm;
const docSource = (text) => text.replace(DOC_HTML, (_, code, fence, id) => code ?? (id ? `\u0001${id}\u0002` : "")).replace(/^\s*# .*(?:\n|$)/, "");

function docBody(page, paths) {
  const link = (content, href) => docInnerLink(content, href, page.caminho, paths);
  const body = h("article", { class: "markdown doc-texto" }, withDocText({ link, cards: docMentions }, () => markdown(docSource(page.texto))));
  const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT), marked = [];
  while (walker.nextNode()) if (walker.currentNode.data.includes("\u0001")) marked.push(walker.currentNode);
  for (const node of marked) node.replaceWith(...node.data.split(/\u0001([\w-]+)\u0002/).map((part, index) => index % 2 ? h("span", { id: "doc-s-" + docSlug(part) }) : part));
  return body;
}

// Títulos da página com o endereço de cada um; a situação do card citado não entra no nome.
function docSections(body) {
  const seen = {};
  return [...body.children].filter((node) => /^H[3-6]$/.test(node.tagName)).map((node) => {
    const copy = node.cloneNode(true);
    copy.querySelectorAll(".doc-card-situacao").forEach((state) => state.remove());
    const text = copy.textContent, slug = docSlug(text);
    seen[slug] = (seen[slug] ?? -1) + 1;
    node.id = "doc-s-" + slug + (seen[slug] ? "-" + seen[slug] : "");
    return { id: node.id.slice(6), text, main: /^H[34]$/.test(node.tagName) };
  });
}

function docReader(page, pages) {
  const path = page.caminho, area = docArea(path), body = docBody(page, new Set([...pages.map((item) => item.caminho), ...(page.fora_da_lista || [])]));
  const sections = docSections(body).filter((section) => section.main), own = docAreaPages(pages, area);
  const links = (list) => list.map((item) => docLink(docHref(item.caminho), { "aria-current": item.caminho === path ? "page" : null }, docShort(docTitle(item))));
  const records = own.filter((item) => docRecord(item.caminho));
  return h("div", { class: "doc-leitor" },
    h("nav", { class: "doc-lado", "aria-label": "Páginas da área" }, h("h2", { class: "doc-cor", ...docColor(area) }, docAreaName(area)),
      docGroups(own.filter((item) => !docRecord(item.caminho))).map(([group, list]) => h("details", { open: list.some((item) => item.caminho === path), ...docColor(area) },
        h("summary", {}, group, h("small", {}, list.length)), links(list))),
      records.length ? h("details", { open: docRecord(path) }, h("summary", {}, "Registros com data", h("small", {}, records.length)), links(records)) : null),
    h("div", { class: "doc-centro" },
      h("div", { class: "doc-barra" }, h("nav", { class: "doc-caminho", "aria-label": "Onde estou" }, docLink("#documentos", {}, "Documentos"), h("span", {}, "/"),
        area ? docLink("#documentos/area/" + encodeURIComponent(area), { class: "doc-cor", ...docColor(area) }, docAreaName(area)) : h("strong", {}, docAreaName(area))),
      h("button", { type: "button", class: "botao", onclick: () => history.back() }, "Voltar"), docPinButton(page, true)),
      h("h2", { class: "doc-titulo" }, docTitle(page)), h("p", { class: "doc-data" }, "Mudou " + docWhen(page.alterada * 1000)),
      page.grande ? h("p", { class: "vazio" }, "Esta página é grande demais para abrir aqui.") : body),
    sections.length > 2 ? h("nav", { class: "doc-lado doc-secoes", "aria-label": "Nesta página" }, h("h2", {}, "Nesta página"),
      sections.map((section) => docLink(docHref(path, section.id), { "data-secao": section.id }, section.text))) : null);
}

// Depois de a tela entrar na página: seção pedida, ou o começo.
function docScroll(section) {
  setTimeout(() => {
    const main = document.getElementById("conteudo");
    main.querySelector(".doc-lado [aria-current=page]")?.scrollIntoView({ block: "nearest" });
    const node = section && document.getElementById("doc-s-" + section);
    if (node) { node.scrollIntoView(); node.classList.add("doc-alvo"); } else main.scrollTop = 0;
    if (!app.docs.espia) main.addEventListener("scroll", docSpy, { passive: true });
    app.docs.espia = true;
    docSpy();
  });
}

// No índice da página, destaca a seção que está sendo lida: a última que já passou do alto da tela.
function docSpy() {
  const links = [...document.querySelectorAll(".doc-secoes a")], main = document.getElementById("conteudo");
  if (!links.length) return;
  const top = main.getBoundingClientRect().top, place = (link) => (document.getElementById("doc-s-" + link.dataset.secao)?.getBoundingClientRect().top ?? Infinity) - top;
  const end = main.scrollTop + main.clientHeight >= main.scrollHeight - 2, asked = docRoute().section;
  // No fim da página, a seção pedida pode não chegar ao alto; vale ela ou a última.
  const current = (end && main.scrollTop > 0 && (links.find((link) => link.dataset.secao === asked && place(link) >= 0) || links.at(-1)))
    || links.filter((link) => place(link) < 120).at(-1) || links[0];
  for (const link of links) {
    if (link !== current) link.removeAttribute("aria-current");
    else if (!link.hasAttribute("aria-current")) { link.setAttribute("aria-current", "location"); link.scrollIntoView({ block: "nearest" }); }
  }
}

// Setas percorrem os resultados da busca, e Enter abre: o escolhido ou, ainda no campo, o primeiro.
async function docKeys(event) {
  if (currentView() !== "documentos" || !app.busca || !["ArrowDown", "ArrowUp", "Enter"].includes(event.key)) return;
  const field = document.getElementById("filtro"), typing = event.target === field;
  if (!typing && (event.key === "Enter" || !event.target.closest?.(".doc-tela .doc-abrir"))) return;
  event.preventDefault();
  if (event.key === "Enter") { clearTimeout(app.buscaTimer); await render(); }  // o que foi digitado agora pode não ter resultado ainda
  const results = [...document.querySelectorAll(".doc-tela .doc-abrir")], next = results.indexOf(event.target) + (event.key === "ArrowUp" ? -1 : 1);
  if (event.key === "Enter") results[0]?.click();
  else if (next < 0) field.focus();
  else results[next]?.focus();
}

async function renderDocs() {
  if (SNAPSHOT) return emptyState("Documentos indisponíveis", "Os documentos aparecem só no painel local do Tasks.");
  const docs = app.docs ||= { versao: 0 }, hash = location.hash, route = docRoute(), moved = docs.rota !== hash;
  // Outro endereço encerra a busca, também ao voltar no navegador. Ao entrar pelo início, a busca trazida de outra tela continua.
  if (docs.endereco !== hash && app.busca && (docs.endereco || route.type)) clearDocSearch();
  docs.endereco = hash;
  // A resposta só troca o que está na tela quando o conteúdo mudou.
  const load = async (name, path) => {
    const data = await chatRequest(path), text = JSON.stringify(data);
    if (docs[name + "Texto"] !== text) { docs[name + "Texto"] = text; docs[name] = data; docs.versao += 1; }
  };
  const query = (app.busca || "").trim(), searching = query.length > 1;
  const stale = moved || !docs.lista || Date.now() - docs.lida > DOC_FRESH;
  if (stale) await load("lista", "/api/docs");
  if (!docs.lista.ligado) return h("p", { class: "vazio" }, "O Docs não está neste computador.");
  const pages = docs.lista.paginas, page = !searching && route.type === "pagina" ? route.target : null;
  if (page && (stale || docs.pagina?.caminho !== page)) {
    try { await load("pagina", "/api/docs/pagina?" + new URLSearchParams({ caminho: page })); } catch (error) {
      if (pages.some((item) => item.caminho === page)) throw error;
      docs.pagina = docs.paginaTexto = null;
    }
  }
  const exists = !!page && docs.pagina?.caminho === page;
  if (searching) await load("achados", "/api/docs/busca?" + new URLSearchParams({ q: query }));
  if (location.hash !== hash) return docs.node || loadingState();  // a pessoa já foi para outra página; a tela dela vem em seguida
  if (stale) docs.lida = Date.now();
  if (exists && docs.aberta !== page) docOpened(page);
  docs.rota = hash;
  docs.aberta = page;
  app.contagem = searching ? docs.achados.titulo.total + docs.achados.texto.total : null;
  const area = route.type === "area" && pages.some((item) => docArea(item.caminho) === route.target), day = docDay();
  if (exists && !document.hidden) docSeen(docs.pagina);
  docs.dia = day;
  // Mudança só nos cards: a mesma tela continua, com rolagem e grupos abertos, e a situação é trocada no lugar.
  const key = JSON.stringify([hash, query, docs.versao, exists, day]);
  if (docs.node && docs.chave === key && !moved) {
    for (const node of docs.node.querySelectorAll(".doc-card")) {
      const task = app.estado.tarefas.find((item) => item.id === node.dataset.tarefa);
      if (task) node.querySelector(".doc-card-situacao").replaceWith(docTaskState(task));
    }
    return docs.node;
  }
  docs.chave = key;
  docs.node = h("section", { class: "doc-tela" }, searching ? docResults(docs.achados, pages)
    : page ? exists ? docReader(docs.pagina, pages) : [h("p", { class: "vazio" }, "Página não encontrada."), docLink("#documentos", {}, "Voltar a Documentos")]
      : area ? docAreaView(pages, route.target) : docHome(pages));
  if (moved && !searching) docScroll(route.section);
  return docs.node;
}

// Tela Materiais (#881): anexos, links e anotações de todos os cards. Só consulta; a edição fica no card.
const MATERIAL_TABS = [["anexos", "Anexos"], ["links", "Links"], ["anotacoes", "Anotações dos cards"]];
const MATERIAL_PRIVACY = [["", "Confidencialidade: todos"], ["confidencial", "Confidencial"], ["geral", "Geral"]];

function materialTab() {
  const tab = pref("materiais.aba", "anexos");
  return MATERIAL_TABS.some(([key]) => key === tab) ? tab : "anexos";
}

// Itens da aba já filtrados, cada um com o seu card, do mais recente para o mais antigo.
// Em "geral", o anexo confidencial entra só pelo documento geral, sem o original.
function materialItems(tab, data, tasks, { busca = "", abertos = false, maquina = "", sigilo = "" } = {}) {
  const index = new Map(tasks.map(task => [task.id, task]));
  const search = busca.trim().toLocaleLowerCase("pt-BR");
  const general = tab === "anexos" && sigilo === "geral", secret = tab === "anexos" && sigilo === "confidencial";
  const text = item => [item.nome, item.url, item.titulo, item.texto, item.documento?.resumo, ...(item.documento?.omitidos || []),
    item.card.numero ? "@" + item.card.numero : "", item.card.titulo, item.card.demanda, item.card.projeto].filter(Boolean).join("\n");
  const stamp = item => Date.parse(item.alterado_em || item.card.atualizada) || 0;
  return (data?.[tab] || []).map(item => ({ ...item, card: index.get(item.tarefa), geral: general && !!item.local })).filter(item => item.card
    && (!abertos || !CLOSED.includes(item.card.papel))
    && (!maquina || materialMachine(item, item.card) === maquina)
    && (!secret || item.local) && (!general || !item.local || item.documento)
    && (!search || text(item).toLocaleLowerCase("pt-BR").includes(search)))
    .sort((a, b) => stamp(b) - stamp(a));
}

// Máquina onde o anexo está guardado; sem essa informação, a do card.
function materialMachine(item, card) {
  return item.maquina || card?.maquina || "";
}

function materialMachines(data, tasks) {
  return [...new Set([...tasks.map(task => task.maquina), ...(data?.anexos || []).map(item => item.maquina)].filter(Boolean))].sort();
}

function materialFilters() {
  return { busca: app.busca || "", abertos: pref("materiais.cards", "") === "abertos", maquina: pref("materiais.maquina", ""),
    sigilo: pref("materiais.confidencialidade", "") };
}

function materialTabsControl(estado) {
  const current = materialTab();
  return MATERIAL_TABS.map(([key, text]) => h("button", { type: "button", class: "contexto-opcao", "aria-pressed": String(key === current),
    onclick: () => { setPref("materiais.aba", key); render(); } },
    app.materiais ? `${text} (${materialItems(key, app.materiais, estado.tarefas, materialFilters()).length})` : text));
}

function materialList(tab, items) {
  const card = item => h("button", { class: "link titulo", type: "button", title: "Abrir o card", onclick: () => openTask(item.card.id) },
    (item.card.numero ? `@${item.card.numero} · ` : "") + item.card.titulo);
  const line = (item, symbol, title, info, actions, extra) => h("li", { class: "caixa materiais-item" },
    h("div", { class: "materiais-topo" }, icon(symbol), h("div", { class: "materiais-nome" }, title),
      h("div", { class: "materiais-acoes" }, actions)),
    h("div", { class: "materiais-card" }, stateIcon(item.card), card(item),
      info.filter(Boolean).map(value => h("span", { class: "sub" }, value))),
    extra);
  if (tab === "links") return items.map(item => {
    const url = taskLinkUrl(item.url), name = item.nome || item.url;
    return line(item, "corrente", url ? h("a", { href: url.href, title: item.url, target: "_blank", rel: "noopener noreferrer" }, name) : name,
      [item.nome && url ? url.hostname : null]);
  });
  if (tab === "anotacoes") {
    const open = app.materiaisAbertos ??= new Set();
    return items.map(item => {
      const key = `${item.tarefa}/${item.numero}`;
      // O Markdown só é montado quando a anotação abre; a atualização automática mantém abertas as que estavam.
      const body = h("div", { class: "markdown" }, open.has(key) ? markdown(item.texto) : null);
      return line(item, "anotacao", `Nota ${String(item.numero).padStart(2, "0")} · ${item.titulo}`, [], null,
        h("details", { class: "material-item", open: open.has(key), ontoggle: event => {
          if (event.target.open) { if (!open.has(key)) fill(body, markdown(item.texto)); open.add(key); } else open.delete(key);
        } }, h("summary", {}, "Ler anotação"), body));
    });
  }
  const viewable = items.filter(item => item.disponivel && !item.geral && previewKind(item.nome)).map(item => ({ item, nome: item.nome, tamanho: item.tamanho,
    nota: item.card.numero ? "@" + item.card.numero : item.card.titulo, load: () => fetchAttachment(item.card.id, item) }));
  return items.map(item => {
    const position = viewable.findIndex(entry => entry.item === item), changed = Date.parse(item.alterado_em);
    if (item.geral) return line(item, "anotacao", item.nome, ["documento geral do anexo confidencial"], null, generalDocument(item.documento));
    return line(item, item.local ? "cadeado" : "clipe", item.nome,
      [item.local ? attachmentPlace(item, !item.disponivel) : item.disponivel ? "compartilhado" : "arquivo não encontrado",
        formatBytes(item.tamanho), Number.isFinite(changed) ? "alterado em " + CHANGE_FULL.format(changed) : null],
      [position < 0 ? null : h("button", { type: "button", class: "botao pequeno", "aria-label": "Visualizar " + item.nome,
        onclick: () => openPreview(viewable, position) }, "Visualizar"),
        item.disponivel ? h("button", { type: "button", class: "botao pequeno", "aria-label": "Baixar " + item.nome,
          onclick: () => downloadAttachment(item.card.id, item) }, "Baixar") : null],
      item.documento ? generalDocument(item.documento, { original: item.disponivel ? null : "O original não está nesta máquina." }) : null);
  });
}

const VIEWS = {
  quadro: {
    titulo: "Quadro de tarefas",
    descricao: "Organize o trabalho por etapa, do planejamento à conclusão.",
    icone: "quadro",
    opcoes(estado) {
      const epicFilter = pref("quadro.epico", "");
      const levelFilter = pref("quadro.nivel", "");
      const waitingFilter = pref("quadro.aguardando", "0");
      const showArchived = pref("quadro.arquivadas", "0") === "1";
      const machines = boardMachines(estado);
      const machineFilter = boardMachineFilter(machines);
      const tasks = work(estado);
      const repositories = [...new Set(tasks.flatMap(taskRepositories))].sort();
      const parentIds = new Set(tasks.map((task) => task.pai));
      const parents = tasks.filter((task) => parentIds.has(task.id)).sort((a, b) => a.titulo.localeCompare(b.titulo, "pt-BR"));
      return [
        h("select", { "aria-label": "Máquina", class: activeFilterClass(machineFilter), onchange: (e) => { setPref("quadro.maquina", e.target.value); render(); } },
          h("option", { value: "", selected: !machineFilter }, "Máquina: todas"),
          machines.map((machine) => h("option", { value: machine, selected: machine === machineFilter }, machine))),
        h("select", { title: "Épico", class: activeFilterClass(epicFilter), onchange: (e) => { setPref("quadro.epico", e.target.value); render(); } },
          h("option", { value: "" }, "Épico: todos"), h("option", { value: "-", selected: epicFilter === "-" }, "Sem épico"),
          estado.epicos.map((e) => h("option", { value: e.id, selected: e.id === epicFilter }, e.titulo))),
        boardSelect("repositorio", "Repositório", [["", "Repositório: todos"], ...repositories.map((repo) => [repo, repo])]),
        boardSelect("pai", "Pai", [["", "Pai: todos"], ...parents.map((task) =>
          [task.id, [task.numero ? `@${task.numero}` : "", task.titulo].filter(Boolean).join(" · ")])]),
        hiddenBoardSelect(tasks, repositories),
        // O card do Quadro não mostra mais o assunto (#1022): o filtro por ele fica aqui.
        estado.assuntos?.length ? boardSelect("assunto", "Assunto", [["", "Assunto: todos"],
          ...estado.assuntos.map((item) => [item.id, item.nome]), ["-", "Sem assunto"]]) : null,
        h("select", { title: "Nível", class: activeFilterClass(levelFilter), onchange: (e) => { setPref("quadro.nivel", e.target.value); render(); } },
          [["", "Nível: todos"], ["epico", "Épicos"], ["historia", "Histórias"], ["tarefa", "Tarefas"], ["-", "Sem nível"]]
            .map(([v, n]) => h("option", { value: v, selected: v === levelFilter }, n))),
        (() => {
          const node = switchInput("Arquivadas", showArchived, (e) => { setPref("quadro.arquivadas", e.target.checked ? "1" : "0"); render(); });
          if (showArchived) node.classList.add("filtro-ativo");
          return node;
        })(),
        boardSelect("prioridade", "Prioridade", [["", "Prioridade: todas"], ...PRIORITIES.map((n) => [String(n), `P${n}`]), ["-", "Sem prioridade"]]),
        boardSelect("tipoTrabalho", "Tipo de trabalho", [["", "Tipo: todos"], ...WORK_TYPES, ["-", "Sem tipo"]]),
        boardSelect("chamados", "Chamados", [["0", "Incluir chamados"], ["1", "Só chamados"], ["ocultar", "Ocultar chamados"]]),
        app.fila?.data?.trabalhos.length || pref("quadro.fila", "") ? boardSelect("fila", "Fila", [["", "Fila: todos"], ["*", "Na fila, qualquer situação"],
          ...Object.entries(QUEUE_STATES).map(([key, [name]]) => [key, name])]) : null,
        h("select", { "aria-label": "Tarefas aguardando", class: activeFilterClass(waitingFilter !== "0"), onchange: (e) => { setPref("quadro.aguardando", e.target.value); render(); } },
          [["0", "Incluir aguardando"], ["1", "Só aguardando"], ["ocultar", "Ocultar aguardando"]]
            .map(([value, text]) => h("option", { value, selected: value === waitingFilter }, text))),
        h("select", { "aria-label": "Ordenar cards", title: "Prioridade: P1 primeiro e, em cada prioridade, a última alteração. Para reordenar na coluna, use Ordenar: manual.",
          onchange: (e) => { setPref("quadro.ordem", e.target.value); render(); } },
          BOARD_ORDERS.map(([value, text]) =>
            h("option", { value, selected: pref("quadro.ordem", "recentes") === value }, text))),
        saveFilterForm(),
      ];
    },
    // Exibido fixo ao lado de "Filtros", mesmo com as opções recolhidas.
    limpar() {
      for (const [name, value] of Object.entries(BOARD_FILTER_DEFAULTS)) setPref("quadro." + name, value);
      searchBoard("");
    },
    render(estado) {
      const map = Object.fromEntries(estado.tarefas.map((t) => [t.id, t]));
      const epicFilter = pref("quadro.epico", "");
      const levelFilter = pref("quadro.nivel", "");
      const showArchived = pref("quadro.arquivadas", "0") === "1";
      const waitingFilter = pref("quadro.aguardando", "0");
      const callsFilter = pref("quadro.chamados", "0");
      const machineFilter = boardMachineFilter(boardMachines(estado));
      const repository = pref("quadro.repositorio", "");
      const parent = pref("quadro.pai", "");
      const priorityFilter = pref("quadro.prioridade", "");
      const subjectFilter = pref("quadro.assunto", "");
      const typeFilter = pref("quadro.tipoTrabalho", "");
      const queueFilter = pref("quadro.fila", "");
      const plan = selectedPlan(estado);
      const planOrder = plan && new Map(plan.itens.map((item, index) => [item.id, index]));
      // No filtro por assunto, o card que só mexe nele vem depois dos que são dele.
      // Ao arrastar na ordem manual, vale só a posição gravada.
      const dragging = app.editando && pref("quadro.ordem", "recentes") === "manual";
      const secondary = (t) => Boolean(subjectFilter) && !dragging && subjectFilter !== "-" && cardSubject(t, estado.tarefas)?.id !== subjectFilter;
      const bySubject = (next) => (a, b) => secondary(a) - secondary(b) || next(a, b);
      const order = bySubject(planOrder ? (a, b) => planOrder.get(a.id) - planOrder.get(b.id) : boardOrder);
      const context = boardContext();
      const tasks = work(estado);
      const family = parent ? descendantIds(tasks, [parent]) : null;
      const repositoryFamily = repository
        ? descendantIds(tasks, tasks.filter((t) => taskRepositories(t).includes(repository)).map((t) => t.id)) : null;
      const hiddenRoots = hiddenBoardValues("ocultas");
      const hiddenRepositories = hiddenBoardValues("repositoriosOcultos");
      const hidden = hiddenRoots.size ? descendantIds(tasks, hiddenRoots) : hiddenRoots;
      const visible = boardSearch(tasks).filter((t) => !hidden.has(t.id) && (!planOrder || planOrder.has(t.id)) && inBoardContext(t, context) && (waitingFilter !== "1" || t.aguardando) &&
        (waitingFilter !== "ocultar" || !t.aguardando) &&
        (callsFilter !== "1" || (t.tipo !== "projeto" && t.demanda)) &&
        (callsFilter !== "ocultar" || (t.tipo === "projeto" || !t.demanda)) &&
        (!hiddenRepositories.size || !taskRepositories(t).some((repo) => hiddenRepositories.has(repo))) &&
        (!repositoryFamily || repositoryFamily.has(t.id)) &&
        (!family || family.has(t.id)) &&
        (!machineFilter || t.maquina === machineFilter) &&
        (!epicFilter || (epicFilter === "-" ? !epicOf(t, map) : epicAncestors(t, map).includes(epicFilter))) &&
        inQueueFilter(t, queueFilter) &&
        (!priorityFilter || (priorityFilter === "-" ? !effectivePriority(t) : String(effectivePriority(t)) === priorityFilter)) &&
        (!subjectFilter || (cardSubject(t, estado.tarefas)?.id || "-") === subjectFilter
          || secondarySubjects(t, estado.tarefas).some((item) => item.id === subjectFilter)) &&
        (!typeFilter || (t.tipo_trabalho || "-") === typeFilter) &&
        (!levelFilter || (levelFilter === "-" ? !t.nivel : t.nivel === levelFilter)));
      const columns = estado.colunas.filter((c) => showArchived || c.papel !== "arquivado");
      // Épicos ficam numa coluna própria no fim (ativos primeiro), com o status do fluxo em cada card.
      const epics = visible.filter((t) => t.nivel === "epico" && columns.some((c) => c.id === t.coluna))
        .sort((a, b) => CLOSED.includes(a.papel) - CLOSED.includes(b.papel) || bySubject(boardOrder)(a, b));
      const items = visible.filter((t) => t.nivel !== "epico");
      app.contagem = items.filter((t) => columns.some((c) => c.id === t.coluna)).length + epics.length;
      const epicCards = () => epics.length ? epics.map((t) => card(t, { status: true, semNivel: true, enxuto: true }))
        : h("p", { class: "vazio", style: "text-align:center;font-size:12px" }, "Nenhum épico");
      const epicColumn = h("div", { class: "coluna coluna-epicos", "data-coluna": "epicos" },
        h("header", {}, h("span", { class: "status" }), h("span", { class: "nome" }, "Épicos"), h("span", { class: "contador" }, String(epics.length))),
        h("div", { class: "itens" }, epicCards()));
      return h("div", { class: "quadro", oncontextmenu: openStatusMenu, onkeydown: (e) => { if (isMenuKey(e)) openStatusMenu(e); } }, columns.map((column) => {
        const cards = items.filter((t) => t.coluna === column.id && !inWaitingGroup(t, columns)).sort(order);
        const waiting = items.filter((t) => inWaitingGroup(t, columns) && waitingHome(t, columns) === column.id).sort(order);
        const shown = closedPreview(column, cards);
        if (!cards.length && !waiting.length && !app.editando) {  // coluna vazia vira faixa estreita com nome e quantidade
          return h("div", { class: `coluna coluna-vazia papel-${column.papel}`, "data-coluna": column.id, title: `${column.nome}: nenhum item` },
            h("header", {}, h("span", { class: "status" }), h("span", { class: "nome" }, column.nome), h("span", { class: "contador" }, "0")));
        }
        return h("div", { class: `coluna papel-${column.papel}`, "data-coluna": column.id,
          ondragover: app.editando ? indicateDrop : null,
          ondragleave: app.editando ? (e) => { if (!e.currentTarget.contains(e.relatedTarget)) clearDrop(); } : null,
          ondrop: app.editando ? (e) => { e.currentTarget.classList.remove("alvo"); dropCard(e, column.id, cards); } : null },
          h("header", {}, h("span", { class: "status" }), h("span", { class: "nome" }, column.nome), h("span", { class: "contador" }, String(cards.length + waiting.length)),
            h("span", { class: "acoes" }, app.editando
              ? h("button", { class: "botao-icone discreto", type: "button", title: "Renomear coluna", "aria-label": "Renomear coluna " + column.nome, onclick: () => renameColumn(column) }, icon("editar"))
              : null)),
          h("div", { class: "itens" }, cards.length ? shown.map((t) => card(t, { enxuto: true })) : waiting.length ? null : h("p", { class: "vazio", style: "text-align:center;font-size:12px" }, "Nenhum item"),
            shown.length < cards.length ? h("button", { class: "botao exibir-todas", type: "button",
              onclick: () => { app.colunasAbertas = { ...(app.colunasAbertas || {}), [column.id]: true }; render(); } },
              `Exibir todas (${cards.length})`) : null,
            waitingGroup(column.id, waiting)));
      }), epicColumn);
    },
  },
  agentes: {
    titulo: "Agentes",
    descricao: "Orquestrador, coordenadores e quem está trabalhando.",
    icone: "usuario",
    semEstado: true,
    async render() {
      if (SNAPSHOT) return emptyState("Agentes indisponíveis", "A lista de agentes aparece só no painel local do Tasks.");
      const reading = loadTeam();
      if ((!reading.dados && !reading.erro) || reading.esperas === undefined || reading.uso === undefined) await reading.primeira;
      if (!reading.dados) return emptyState("Agentes indisponíveis", reading.erro);
      if (!app.equipeContada) {  // uma contagem por abertura
        app.equipeContada = true;
        postAgent({ acao: "lista", recorte: "tudo" }).catch(() => {});
      }
      app.contagem = reading.dados.coordenadores.length;
      return teamPage(reading.dados, reading.esperas || [], reading.uso, reading);
    },
  },
  conversas: {
    titulo: "Conversas",
    descricao: "Últimas mensagens e respostas de várias conversas, lado a lado.",
    icone: "conversa",
    // Devolve sempre o mesmo nó: a atualização não perde a rolagem nem o que a pessoa abriu.
    render() {
      if (SNAPSHOT) return emptyState("Conversas indisponíveis", "As conversas aparecem só no painel local do Tasks.");
      if (!app.chats) createChats();
      loadChats();
      return app.chats.node;
    },
  },
  fila: {
    titulo: "Fila de trabalhos",
    descricao: "Trabalhos que rodam sozinhos neste computador.",
    icone: "fila",
    // Devolve sempre o mesmo nó: a atualização não perde o foco nem o número em edição.
    render() {
      if (SNAPSHOT) return emptyState("Fila indisponível", "A fila aparece só no painel local do Tasks.");
      if (!app.fila?.node) createQueue();
      drawQueue();
      loadQueue();
      return app.fila.node;
    },
  },
  anotacoes: {
    titulo: "Anotações",
    descricao: "Textos livres com nome e versões.",
    icone: "anotacao",
    // Devolve sempre o mesmo nó: atualização automática não apaga nem tira o foco do texto em edição.
    render() {
      if (SNAPSHOT) return emptyState("Anotações indisponíveis", "As anotações aparecem só no painel local do Tasks.");
      if (!app.notas) createNotes();
      drawNotesList();
      loadNotes().catch((error) => announce("Não foi possível carregar as anotações: " + error.message));
      return app.notas.node;
    },
  },
  prazos: {
    titulo: "Calendário",
    descricao: "Calendário e agenda das tarefas com prazo.",
    icone: "prazos",
    opcoes() {
      return [h("select", { "aria-label": "Apresentação do calendário", onchange: (e) => { setPref("prazos.modo", e.target.value); render(); } },
        [["mes", "Mês"], ["agenda", "Agenda"]].map(([value, text]) => h("option", { value, selected: calendarMode() === value }, text)))];
    },
    render(estado) {
      const rows = deadlineTasks(filtered(work(estado)));
      app.contagem = rows.length;
      const agenda = app.prazoDia ? rows.filter((t) => t.prazo === app.prazoDia) : rows;
      const groups = [
        { title: "Atrasados", icon: "alerta", class: "atrasada", test: (days) => days < 0 },
        { title: "Próximos 2 dias", icon: "calendario", class: "proximo", test: (days) => days >= 0 && days <= 2 },
        { title: "Mais adiante", icon: "prazos", class: "", test: (days) => days > 2 },
      ];
      return h("section", { class: "prazos-visao" + (calendarMode() === "agenda" ? " so-agenda" : "") },
        calendarMode() === "agenda" ? null : deadlineCalendar(rows, estado.hoje),
        h("section", { class: "prazos-lista", "aria-label": "Agenda de prazos" },
          h("div", { class: "prazos-agenda-topo" },
            h("h2", { id: "prazos-agenda-titulo", tabindex: "-1" }, app.prazoDia ? "Prazos de " + fmtDate(app.prazoDia) : "Todos os prazos"),
            app.prazoDia ? h("button", { class: "botao pequeno", type: "button", onclick: () => { app.prazoDia = null; render(); } }, "Ver todos") : null),
          !agenda.length ? emptyState(app.prazoDia ? "Nenhum prazo neste dia" : app.busca ? "Nenhum prazo com esse filtro" : "Nenhuma tarefa aberta com prazo", "Os prazos aparecem aqui quando definidos nas tarefas.") : groups.map((group) => {
            const items = agenda.filter((task) => group.test(daysUntil(task.prazo)));
            if (!items.length) return null;
            return h("section", { class: "prazo-grupo " + group.class },
              h("header", {}, h("h3", {}, icon(group.icon), group.title), h("span", { class: "contador" }, items.length)),
              items.map((task, index) => {
                const days = daysUntil(task.prazo);
                const sameDay = index > 0 && items[index - 1].prazo === task.prazo;  // mesma data: um cabeçalho só
                const date = new Date(task.prazo + "T12:00:00");
                const month = date.toLocaleDateString("pt-BR", { month: "short" }).replace(".", "");
                const distance = days < 0 ? `${-days} dia${days === -1 ? "" : "s"} de atraso` : days === 0 ? "Hoje" : days === 1 ? "Amanhã" : `Em ${days} dias`;
                return h("article", { class: "prazo-item " + group.class + (sameDay ? " mesma-data" : "") },
                  h("time", { class: "prazo-data", datetime: task.prazo, "aria-label": fmtDate(task.prazo) },
                    h("strong", {}, task.prazo.slice(8, 10)), h("span", {}, month + (task.prazo.slice(0, 4) !== estado.hoje.slice(0, 4) ? " " + task.prazo.slice(0, 4) : ""))),
                  h("div", { class: "prazo-conteudo" }, h("div", { class: "prazo-titulo" }, stateIcon(task), titleLink(task)),
                    h("div", { class: "prazo-meta" },
                      pill((LEVEL[task.nivel] || LEVEL.tarefa)[0], (LEVEL[task.nivel] || LEVEL.tarefa)[1]),
                      task.codigo ? pill(task.codigo, "gray", { icon: "repo", title: "Código" }) : null,
                      h("span", { class: "selo neutro" }, h("span", { class: `status papel-${task.papel}` }), columnName(task.coluna)))),
                  h("span", { class: "prazo-indicador" }, days < 0 ? icon("alerta") : icon("calendario"), distance));
              }));
          })));
    },
  },
  perguntas: {
    titulo: "Decisões",
    descricao: "O que espera por você em todos os chats, nos cards e na fila.",
    icone: "pergunta",
    semEstado: true,
    render(estado) {
      if (!SNAPSHOT) return renderDecisions();
      const questions = filtered(estado.tarefas.filter((t) => t.tipo === "pergunta"));
      app.contagem = questions.length;
      const open = questions.filter((t) => !t.resposta && !CLOSED.includes(t.papel));
      const answered = questions.filter((t) => t.resposta).sort((a, b) => (b.atualizada || "").localeCompare(a.atualizada || "")).slice(0, 10);
      const about = (t) => {
        const target = t.sobre && estado.tarefas.find((x) => x.id === t.sobre);
        return target ? h("button", { class: "link pergunta-vinculo", type: "button", title: "Abrir tarefa relacionada", onclick: () => openTask(target.id) }, icon("camadas"), target.titulo) : null;
      };
      const questionCard = (task, answered) => h("li", { class: "pergunta-card" + (answered ? " respondida" : "") },
        h("div", { class: "pergunta-topo" }, icon(answered ? "check" : "pergunta", answered ? "estado-aberto" : "estado-pergunta"),
          h("h3", {}, task.titulo), answered ? h("span", { class: "indicador-respondida" }, "Respondida") : null),
        h("p", { class: "vazio" }, answered ? "Destinatário: " + questionRecipient(task) : questionStatus(task),
          task.enviada_em ? " · Enviada em " + fullDate(task.enviada_em) : null),
        answered ? about(task) : null,  // abertas já ficam agrupadas sob a tarefa
        answered ? h("details", { class: "pergunta-resposta" }, h("summary", {}, icon("seta"), h("span", { class: "resposta-resumo" }, task.resposta)), h("p", {}, task.resposta))
          : h("details", { class: "passo recolhivel" }, h("summary", {}, "Como responder"),
            h("p", {}, `Responda ao agente mencionando esta pergunta${task.numero ? ` (@${task.numero})` : ""}.`),
            h("p", { class: "comando-secundario" }, "Ou pela linha de comando: ", h("code", {}, `task answer ${task.id} <resposta>`), " ",
              h("button", { class: "botao pequeno", type: "button", onclick: (e) => copy(`task answer ${task.id} `, e.currentTarget) }, icon("copiar"), "Copiar"))));
      // Abertas agrupadas pela tarefa relacionada; respondidas ficam recolhidas, em segundo plano.
      const byTask = open.reduce((groups, t) => {
        const key = t.sobre || "";
        (groups[key] = groups[key] || []).push(t);
        return groups;
      }, {});
      const taskTitle = (id) => (estado.tarefas.find((x) => x.id === id) || {}).titulo;
      return h("section", {},
        h("h2", {}, "Aguardando resposta", h("span", { class: "contador" }, open.length)),
        open.length ? Object.entries(byTask).map(([id, items]) => h("section", { class: "perguntas-grupo" },
          h("h3", { class: "perguntas-grupo-titulo" }, id && taskTitle(id)
            ? h("button", { class: "link", type: "button", onclick: () => openTask(id) }, icon("camadas"), taskTitle(id)) : "Sem tarefa relacionada",
            h("span", { class: "contador" }, items.length)),
          h("ul", { class: "perguntas" }, items.map((t) => questionCard(t, false)))))
          : emptyState(app.busca ? "Nenhuma pergunta com esse filtro" : "Tudo respondido por aqui", "As decisões pendentes aparecem aqui."),
        answered.length ? h("details", { class: "perguntas-respondidas" },
          h("summary", {}, `Respondidas recentes (${answered.length})`),
          h("ul", { class: "perguntas" }, answered.map((t) => questionCard(t, true)))) : null);
    },
  },
  semana: {
    titulo: "Semana",
    descricao: "Limites de uso, atividade e rotinas da semana.",
    icone: "semana",
    parte: () => SNAPSHOT ? "" : pref("semana.aba", "limites"),
    esperando: () => h("section", {}, SNAPSHOT ? null : weekTabs(pref("semana.aba", "limites")), loadingState()),
    adiante(estado) {
      const first = app.plano || estado.hoje, ref = app.semana || estado.hoje, day = app.rotinas || estado.hoje;
      return ["/api/plano?data=" + first, "/api/semana?data=" + ref, "/api/ficha?semana=1&data=" + ref, "/api/rotinas?data=" + day];
    },
    async render(estado) {
      const tab = SNAPSHOT ? "atividade" : pref("semana.aba", "limites");  // a cópia estática só leva a atividade
      if (tab === "rotinas") {
        const day = app.rotinas || estado.hoje;
        return h("section", { class: "rotinas" }, weekTabs("rotinas"), weekRoutines(await api("/api/rotinas?data=" + day), day));
      }
      if (tab !== "atividade") {
        const first = app.plano || estado.hoje;  // período próprio: abre em hoje e não muda o da Atividade
        return h("section", {}, weekTabs("limites"), weekLimits(await api("/api/plano?data=" + first), first));
      }
      const ref = app.semana || estado.hoje;
      const [week, sheetWeek] = await Promise.all([api("/api/semana?data=" + ref), api("/api/ficha?semana=1&data=" + ref)]);
      const withTime = (day) => day.horas + (day.informado_com_horario || 0);
      const hasTimed = week.dias.some((day) => day.informado_com_horario > 0);
      const total = week.dias.reduce((sum, day) => sum + withTime(day), 0);
      const accumulated = week.dias.reduce((sum, d) => sum + (d.acumulado ?? d.horas), 0);
      const peak = Math.max(1, ...week.dias.map(withTime));
      return h("section", {},
        SNAPSHOT ? null : weekTabs("atividade"),  // a cópia estática não leva o plano
        dayNav("semana", ref, 7, `Semana de ${fmtDate(week.inicio)}`),
        // Resumo e rateio lado a lado, antes dos dias: o total e a divisão por código ficam juntos.
        h("div", { class: "semana-resumo" },
          h("div", { class: "semana-totais" },
            h("div", { class: "numero" }, h("b", { title: recordedTime(total) }, summaryTime(total)), h("span", { class: "numero-icone" }, icon("ficha")), h("span", { class: "numero-nome" }, hasTimed ? "Tempo com horário" : "Capturado (estimativa)")),
            h("p", { class: "vazio" }, `Acumulado ${summaryTime(accumulated)}: soma as frentes simultâneas e os lançamentos sem horário.`)),
          h("details", { class: "totais-semana ficha-detalhes", open: pref("semana.rateio", "0") === "1",
            ontoggle: (event) => setPref("semana.rateio", event.currentTarget.open ? "1" : "0") },
            h("summary", {}, icon("ficha"), h("span", {}, "Rateio sugerido na semana"),
              sheetWeek.totais?.length ? h("span", { class: "ficha-detalhes-meta" }, `${sheetWeek.totais.length} ${sheetWeek.totais.length === 1 ? "código" : "códigos"}`) : null),
            !Array.isArray(sheetWeek.totais) ? h("p", { class: "vazio" }, "Totais semanais disponíveis no painel local.")
              : sheetWeek.totais.length ? h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Tipo"), h("th", {}, "Código"), h("th", { class: "num" }, "Total"))),
              h("tbody", {}, sheetWeek.totais.map((r) => h("tr", {}, h("td", {}, label(r.tipo)), h("td", {}, r.codigo || "Sem código"), h("td", { class: "num" }, summaryTime(r.total))))))
              : h("p", { class: "vazio" }, "Sem horas que contam na ficha nesta semana."))),
        h("h2", {}, "Por dia", h("span", { class: "legenda-barra" }, "barra: atividade em relação ao dia mais ativo")),
        h("div", { class: "semana-grade" }, week.dias.map((day) => day.data > estado.hoje && !withTime(day) && !day.informado
          ? h("article", { class: "dia-card futuro" },  // dia futuro compacto
            h("div", { class: "dia-topo" }, h("span", {}, weekday(day.data)), h("strong", {}, day.data.slice(8, 10))),
            h("p", { class: "dia-vazio" }, "Ainda não chegou"))
          : h("article", {
          class: "dia-card" + (day.data === estado.hoje ? " hoje" : ""),
        },
          h("div", { class: "dia-topo" },
            h("button", { class: "link", type: "button", disabled: !!SNAPSHOT && day.data !== SNAPSHOT.ficha.data,
              title: SNAPSHOT && day.data !== SNAPSHOT.ficha.data ? "Ficha deste dia disponível no painel local" : "Abrir ficha de " + fmtDate(day.data),
              onclick: () => { app.ficha = day.data; location.hash = "ficha"; } },
              h("span", {}, weekday(day.data)), h("strong", {}, day.data.slice(8, 10)))),
          h("div", { class: "dia-horas" }, h("strong", { title: recordedTime(withTime(day)) }, summaryTime(withTime(day))), h("span", {}, day.informado_com_horario ? "com horário" : "capturadas")),
          h("p", { class: "vazio" }, `Acumulado: ${summaryTime(day.acumulado ?? day.horas)}`),
          day.informado ? h("p", { class: "vazio" }, `Informado: ${recordedTime(day.informado)}`) : null,
          h("div", { class: "dia-barra", "aria-hidden": "true", title: "Atividade em relação ao dia mais ativo da semana" }, h("i", { style: `width:${Math.round(withTime(day) / peak * 100)}%` })),
          day.tarefas.length ? h("ul", { class: "dia-tarefas" }, day.tarefas.slice(0, 3).map((task) =>
            h("li", {}, h("button", { class: "link", type: "button", title: task.titulo, onclick: () => openTask(task.tarefa) }, task.titulo), h("span", {}, recordedTime(task.horas + (task.informado || 0))))))
            : h("p", { class: "dia-vazio" }, day.data > estado.hoje ? "Ainda não chegou" : "Sem atividade"),
          day.tarefas.length > 3 ? h("button", { class: "link dia-mais", type: "button", disabled: !!SNAPSHOT && day.data !== SNAPSHOT.ficha.data,
            onclick: () => { app.ficha = day.data; location.hash = "ficha"; } }, `+${day.tarefas.length - 3} tarefas na ficha`) : null))));
    },
  },
  ficha: {
    titulo: "Ficha de horas",
    descricao: "Compare os tempos do dia e revise seus lançamentos.",
    icone: "ficha",
    async render(estado) {
      const day = SNAPSHOT ? SNAPSHOT.ficha.data : app.ficha || estado.hoje;
      const sheet = await api("/api/ficha?data=" + day);
      const rows = sheet.linhas;
      const code = (row, task) => task ? h("button", { class: "link ficha-codigo", type: "button", title: "Abrir card: " + task.titulo,
        "aria-label": `Abrir card ${row.codigo}: ${task.titulo}`, onclick: () => openTask(task.id) }, row.codigo || "Sem código")
        : h("strong", { class: "ficha-codigo" }, row.codigo || "Sem código");
      const pendingWindows = (app.rascunho.correcoes || []).some((c) => c.data === day);
      const capturedSheet = rows.reduce((sum, row) => sum + (row.capturado || 0), 0);
      const capturedExtras = sheet.extras.reduce((sum, row) => sum + (row.capturado || 0), 0);
      const registeredExtras = sheet.extras.reduce((sum, row) => sum + extraRecorded(row), 0);
      const registeredSheet = rows.reduce((sum, row) => sum + (row.registrado ?? row.capturado ?? 0), 0);
      const difference = sheet.horas_dia - registeredSheet;
      const hasManual = !!sheet.informado_total;
      const timedManual = sheet.informado_com_horario || 0;
      const timeline = [...(sheet.janelas || []), ...(sheet.intervalos_informados || [])]
        .sort((a, b) => a.janela.localeCompare(b.janela));
      const balance = sheet.horas_dia - sheet.total;
      const metric = (name, value, detail, symbol) => h("div", { class: "ficha-metrica" },
        h("span", { class: "ficha-metrica-nome" }, icon(symbol), name),
        h("strong", { title: recordedTime(value) }, summaryTime(value)), h("span", { class: "ficha-metrica-detalhe" }, detail));
      const estimate = SNAPSHOT ? null : await estimateSection();
      return h("section", { class: "ficha-dia" },
        h("div", { class: "ficha-periodo" }, dayNav("ficha", day, 1, `${weekday(day)} ${fmtDate(day)}`),
          h("span", { class: "ficha-jornada" }, `Jornada de ${recordedTime(sheet.horas_dia)}`)),
        h("div", { class: "ficha-indicadores", "aria-label": "Resumo do dia" },
          // Composição com segundos: as parcelas somam exatamente o total, sem parecer divergência de arredondamento.
          timedManual ? metric("Tempo com horário", sheet.atividade_com_horario,
            `${recordedTime(sheet.capturado_total)} capturado + ${recordedTime(timedManual)} informado`, "ficha")
            : metric("Capturado", sheet.capturado_total, `${recordedTime(capturedSheet)} na ficha + ${recordedTime(capturedExtras)} extras`, "ficha"),
          metric("Rateio sugerido", sheet.total, "Demandas e projetos", "camadas"),
          metric(balance >= 0 ? "Saldo após rateio" : "Acima da jornada", Math.abs(balance),
            balance >= 0 ? "Para completar a jornada" : "Revise os tempos do dia", "alvo")),
        pendingWindows ? h("p", { class: "aviso" }, "Salve as correções de janelas para atualizar os totais.") : null,
        h("section", { class: "ficha-lancamentos", "aria-labelledby": "ficha-lancamentos-titulo" },
          h("header", { class: "ficha-secao-topo" }, h("h2", { id: "ficha-lancamentos-titulo" }, "Demandas e projetos"),
            h("span", { class: "contador" }, rows.length)),
          rows.length ? h("div", { class: "ficha-tabela" + (hasManual ? " com-informado" : "") }, h("table", {},
            h("thead", {}, h("tr", {}, ["Item", "Capturado", ...(hasManual ? ["Informado"] : []), "Rateado", "Observação"].map((c) =>
              h("th", { scope: "col", class: ["Capturado", "Informado", "Rateado"].includes(c) ? "num" : null }, c)))),
            h("tbody", {}, rows.map((r) => {
              const task = sheetTask(r, estado.tarefas);
              return h("tr", {},
                h("td", { class: "ficha-item", "data-label": "Item" },
                  h("div", { class: "ficha-item-origem" }, task ? stateIcon(task) : icon("camadas"), code(r, task), h("span", {}, r.rotulo)),
                  task ? h("button", { class: "link ficha-item-titulo", type: "button", onclick: () => openTask(task.id) }, task.titulo) : null),
                h("td", { class: "num ficha-tempo", "data-label": "Capturado" }, r.capturado ? recordedTime(r.capturado)
                  : h("span", { class: "ficha-sem-captura", title: "Sem captura individual neste código" }, "Sem captura individual")),
                hasManual ? h("td", { class: "num ficha-tempo", "data-label": "Informado" }, recordedTime(r.informado)) : null,
                h("td", { class: "num ficha-tempo ficha-rateado", "data-label": "Rateado" }, r.total ? recordedTime(r.total) : "—"),
                h("td", { class: "ficha-observacao", "data-label": "Observação" },
                  (r.observacao || "").trim() ? h("div", { class: "ficha-observacao-texto" }, r.observacao)
                    : h("span", { class: "ficha-sem-observacao", title: "Demanda dispensa observação" }, "—"),
                  (r.observacao || "").trim() ? h("button", { class: "botao ficha-copiar", type: "button", onclick: (e) => copy(r.observacao, e.currentTarget) }, icon("copiar"), "Copiar observação") : null,
                  r.complemento ? h("details", { class: "ficha-complemento" }, h("summary", {}, "Complemento local"), h("div", { class: "markdown" }, markdown(r.complemento))) : null));
            })))) : h("div", { class: "estado-vazio" }, icon("ficha"), h("h3", {}, "Nenhuma hora que conta na ficha neste dia."),
              h("p", {}, "Escolha outro dia ou confira os detalhes de atividade abaixo."))),
        h("div", { class: "ficha-apoio" },
          h("details", { class: "ficha-detalhes" },
            h("summary", {}, icon("livro"), h("span", {}, "Como ler os tempos")),
            h("div", { class: "ficha-detalhes-corpo" },
              h("dl", { class: "ficha-definicoes" },
                h("div", {}, h("dt", {}, "Capturado"), h("dd", {}, "Estimativa por janelas de 30 minutos. Janelas antigas valem 15 minutos. Frentes simultâneas dividem o tempo sobreposto.")),
                h("div", {}, h("dt", {}, "Rateado"), h("dd", {}, "Sugestão com até 50% de margem, limitada a 1h por código e ao saldo da jornada. Você decide o que apontar.")),
                h("div", {}, h("dt", {}, "Informado"), h("dd", {}, "Lançamento manual. Com início e fim, tem prioridade nos minutos sobrepostos à captura.")),
                h("div", {}, h("dt", {}, "Acumulado"), h("dd", {}, `${recordedTime(sheet.acumulado_total)} somando frentes simultâneas e lançamentos existentes.`))),
              h("p", { class: "ficha-nota" }, `Capturado na ficha: ${recordedTime(capturedSheet)} · Extras: ${recordedTime(capturedExtras)}`),
              hasManual ? h("p", { class: "ficha-nota" }, `Informado: ${recordedTime(timedManual)} com horário · ${recordedTime(Math.max(0, sheet.informado_total - timedManual))} sem horário`) : null,
              h("p", { class: "ficha-nota" }, difference >= 0 ? `Saldo usando a base capturada/informada: ${recordedTime(difference)}` : `Base acima da jornada: ${recordedTime(-difference)}`))),
          h("details", { class: "ficha-detalhes" },
            h("summary", {}, icon("laptop"), h("span", {}, "Extras"), h("span", { class: "ficha-detalhes-meta" }, `${sheet.extras.length} · ${recordedTime(registeredExtras)}`)),
            h("div", { class: "ficha-detalhes-corpo" }, h("p", { class: "ficha-nota" }, "Atividades fora do total da ficha."),
              sheet.extras.length ? h("ul", { class: "ficha-lista-extras" }, sheet.extras.map((e) => h("li", {},
                h("button", { class: "link", type: "button", onclick: () => openTask(e.tarefa) }, e.titulo), h("strong", { title: extraDetail(e) }, recordedTime(extraRecorded(e))))))
                : h("p", { class: "vazio" }, "Nenhum extra."))),
          h("details", { class: "ficha-detalhes ficha-janelas", open: app.editando || pendingWindows },
            h("summary", {}, icon("historico"), h("span", {}, "Janelas de atividade"), h("span", { class: "ficha-detalhes-meta" }, timeline.length)),
            h("div", { class: "ficha-detalhes-corpo" },
              h("p", { class: "ficha-nota" }, app.editando ? "Desconsidere as janelas que não representam trabalho e salve as alterações." : "Use Editar para revisar quais janelas entram nos tempos do dia."),
              timeline.length ? h("div", { class: "ficha-tabela-apoio" }, h("table", {},
                h("thead", {}, h("tr", {}, ["Horário", "Tarefa", "Estado", ...(app.editando ? ["Ação"] : [])].map((c) => h("th", { scope: "col" }, c)))),
                h("tbody", {}, timeline.map((j) => {
                  if (j.fim) return h("tr", {},
                    h("td", {}, `${j.janela}–${j.fim} · ${recordedTime(j.minutos / 60)}`),
                    h("td", {}, h("button", { class: "link", type: "button", onclick: () => openTask(j.tarefa) }, j.titulo)),
                    h("td", {}, h("span", { class: "selo neutro" }, "Informado")), app.editando ? h("td", {}) : null);
                  const pending = (app.rascunho.correcoes || []).find((c) => c.data === day && c.janela === j.janela && c.tarefa === j.tarefa);
                  const ignored = pending && "ignorar" in pending ? pending.ignorar : j.ignorar;
                  const target = pending && pending.para ? windowTargets().find((t) => t.id === pending.para) : null;
                  return h("tr", {}, h("td", {}, `${j.janela} · ${j.minutos ?? 15} min`), h("td", {}, target ? `${j.titulo} → ${target.titulo}` : j.titulo),
                    h("td", {}, h("span", { class: "selo neutro" }, ignored ? "Desconsiderada" :
                      j.minutos_cobertos ? `${j.minutos_cobertos} min cobertos por informado` : "Considerada")),
                    app.editando ? h("td", { class: "janela-acoes" },
                      h("button", { class: "botao", type: "button", onclick: () => toggleWindow(day, j, !ignored) }, ignored ? "Considerar" : "Desconsiderar"),
                      h("select", { "aria-label": "Mover janela para outra tarefa", onchange: (e) => moveWindow(day, j, e.target.value) },
                        h("option", { value: "" }, "Mover para…"),
                        windowTargets().filter((t) => t.id !== j.tarefa)
                          .map((t) => h("option", { value: t.id, selected: target && target.id === t.id }, (t.numero ? `@${t.numero} ` : "") + t.titulo)))) : null);
                })))) : h("p", { class: "vazio" }, "Nenhuma janela registrada neste dia."))),
          estimate ? h("details", { class: "ficha-detalhes", open: new URLSearchParams(location.search).get("calibracao") === "1" },
            h("summary", {}, icon("alvo"), h("span", {}, "Calibração de estimativas")),
            h("div", { class: "ficha-detalhes-corpo ficha-tabela-apoio" }, estimate)) : null));
    },
  },
  materiais: {
    titulo: "Materiais",
    descricao: "Anexos, links e anotações de todos os cards.",
    icone: "clipe",
    opcoes(estado) {
      const { abertos, maquina, sigilo } = materialFilters();
      const machines = materialMachines(app.materiais, estado.tarefas);
      if (maquina && !machines.includes(maquina)) machines.push(maquina);
      return [
        h("select", { "aria-label": "Cards", class: activeFilterClass(abertos), onchange: (e) => { setPref("materiais.cards", e.target.value); render(); } },
          [["", "Cards: todos"], ["abertos", "Só cards abertos"]].map(([value, text]) =>
            h("option", { value, selected: (value === "abertos") === abertos }, text))),
        h("select", { "aria-label": "Máquina", class: activeFilterClass(maquina), onchange: (e) => { setPref("materiais.maquina", e.target.value); render(); } },
          [["", "Máquina: todas"], ...machines.map(name => [name, name])].map(([value, text]) => h("option", { value, selected: value === maquina }, text))),
        materialTab() === "anexos" ? h("select", { "aria-label": "Confidencialidade", class: activeFilterClass(sigilo),
          onchange: (e) => { setPref("materiais.confidencialidade", e.target.value); render(); } },
          MATERIAL_PRIVACY.map(([value, text]) => h("option", { value, selected: value === sigilo }, text))) : null,
      ].filter(Boolean);
    },
    limpar() {
      setPref("materiais.cards", "");
      setPref("materiais.maquina", "");
      setPref("materiais.confidencialidade", "");
      app.busca = document.getElementById("filtro").value = "";
      render();
    },
    async render(estado) {
      if (SNAPSHOT) return emptyState("Materiais indisponíveis", "Anexos, links e anotações aparecem só no painel local do Tasks.");
      const materials = await api("/api/materiais");
      if (materials !== app.materiais) {
        app.materiais = materials;
        if (currentView() === "materiais") {
          fill(document.getElementById("contexto"), materialTabsControl(estado));
          fill(document.getElementById("opcoes"), VIEWS.materiais.opcoes(estado));
        }
      }
      const tab = materialTab(), filters = materialFilters();
      const items = materialItems(tab, app.materiais, estado.tarefas, filters);
      app.contagem = items.length;
      if (items.length) return h("ul", { class: "materiais" }, materialList(tab, items));
      const narrowed = filters.busca.trim() || filters.abertos || filters.maquina || (tab === "anexos" && filters.sigilo);
      return emptyState(narrowed ? "Nada encontrado com essa busca e esses filtros" : "Nada por aqui ainda",
        narrowed ? "Tente outro termo ou use Limpar filtros." : "Inclua anexos, links e anotações pelo botão Editar do card.");
    },
  },
  documentos: {
    titulo: "Documentos",
    descricao: "Páginas do Docs deste computador, só para leitura.",
    icone: "livro",
    parte: () => { const { type, target } = docRoute(); return [type, target].join("/"); },  // trocar de seção não é outra página
    render: () => renderDocs(),
  },
  historico: {
    titulo: "Registro de alterações",
    descricao: "Ações do agente e do quadro, com as mudanças que ainda precisam de análise.",
    icone: "historico",
    async render(estado) {
      const limit = app.historicoLimite || 200;
      const data = await api("/api/historico?limite=" + limit);
      const onlyPending = pref("historico.pendentes", "0") === "1";
      const origin = pref("historico.origem", "");
      const titles = Object.fromEntries(estado.tarefas.map((t) => [t.id, t.titulo]));
      const search = (app.busca || "").trim().toLowerCase();
      const rows = data.eventos.filter((e) => (!onlyPending || e.pendente) && (!origin || e.origem === origin) &&
        (!search || [when(e.ts), e.origem, e.acao, titles[e.tarefa], eventDetail(e, titles)].join(" ").toLowerCase().includes(search)));
      const actions = {
        criar: ["tarefa", "Tarefa criada"], editar: ["editar", "Tarefa atualizada"],
        mover: ["seta", "Card movido"], reordenar: ["camadas", "Ordem ajustada"],
        iniciar: ["alvo", "Tarefa iniciada"], horas: ["ficha", "Horas registradas"],
        analise: ["check", "Ações analisadas"], capturar: ["camadas", "Tarefas capturadas"],
        responder: ["pergunta", "Pergunta respondida"], arquivar: ["arquivado", "Tarefa arquivada"],
        coluna: ["quadro", "Coluna atualizada"], ficha: ["ficha", "Ficha atualizada"],
        complemento: ["cadeado", "Complemento atualizado"],
        "renomear-coluna": ["quadro", "Coluna renomeada"], "corrigir-janelas": ["ficha", "Janelas corrigidas"],
        conversas_tela: ["conversa", "Tela Conversas aberta"], conversas_lida: ["check", "Resposta marcada como lida"],
        conversas_abrir: ["conversa", "Conversa aberta"], agente_lista: ["usuario", "Tela Agentes aberta"],
        agente_ficha: ["usuario", "Ficha do agente aberta"],
      };
      app.contagem = rows.length;
      return h("section", {},
        h("div", { class: "filtros" },
          h("span", {}, icon("historico"), ` ${data.eventos.length} de ${data.total} ações carregadas · ${data.pendentes} não analisadas`),
          switchInput("Só não analisadas", onlyPending, (e) => { setPref("historico.pendentes", e.target.checked ? "1" : "0"); render(); }),
          h("label", {}, "Origem ", h("select", { onchange: (e) => { setPref("historico.origem", e.target.value); render(); } },
            [["", "Todas"], ["agente", "Agente"], ["quadro", "Quadro"]].map(([v, n]) => h("option", { value: v, selected: v === origin }, n))))),
        // Linhas compactas agrupadas por dia: ação, tarefa, origem e horário; o detalhe fica recolhido.
        rows.length ? Object.entries(rows.reduce((days, event) => {
          const day = when(event.ts).split(" ")[0] || "Sem data";
          (days[day] = days[day] || []).push(event);
          return days;
        }, {})).map(([day, events]) => h("section", { class: "historico-dia" },
          h("h2", {}, day, h("span", { class: "contador" }, events.length)),
          h("ol", { class: "historico-lista", "aria-label": "Ações de " + day }, (() => {
            const row = (event, extra) => {
              const action = actions[event.acao] || ["historico", event.acao];
              const detail = eventDetail(event, titles);
              const source = event.origem === "agente" ? "Agente" : event.origem === "quadro" ? "Quadro" : event.origem;
              const target = event.tarefa ? h("button", { class: "link titulo", type: "button", onclick: () => openTask(event.tarefa) }, titles[event.tarefa] || event.tarefa)
                : event.coluna ? h("span", { class: "titulo" }, columnName(event.coluna)) : h("span", { class: "titulo" });
              return h("li", { class: "evento-linha" + (event.pendente ? " pendente" : "") },
                h("span", { class: "evento-icone", title: action[1] }, icon(action[0])),
                h("span", { class: "evento-acao", title: event.acao }, action[1]), target,
                event.pendente ? h("span", { class: "indicador-pendente", title: "Não analisada" }, "não analisada") : null,
                h("span", { class: "evento-origem" }, source),
                h("time", { class: "evento-hora", datetime: event.ts, title: when(event.ts) }, when(event.ts).split(" ").slice(1).join(" ") || when(event.ts)),
                detail ? h("details", { class: "evento-detalhes" }, h("summary", {}, "Detalhes"), h("p", {}, detail)) : null,
                extra || null);
            };
            // Ações consecutivas da mesma tarefa viram um grupo: a mais recente aparece e as demais ficam em "+N ações".
            const groups = [];
            for (const event of events) {
              const last = groups[groups.length - 1];
              if (last && event.tarefa && last[0].tarefa === event.tarefa) last.push(event);
              else groups.push([event]);
            }
            return groups.map((group) => group.length === 1 ? row(group[0])
              : row(group[0], h("details", { class: "evento-grupo" }, h("summary", {}, `+${group.length - 1} ${group.length === 2 ? "ação" : "ações"} nesta tarefa`),
                h("ol", { class: "historico-lista" }, group.slice(1).map((event) => row(event))))));
          })())))
          : emptyState("Nenhuma ação com esses filtros", "Tente outra origem ou desmarque o filtro de ações não analisadas."),
        data.total > limit ? h("p", {}, h("button", { class: "botao", type: "button", onclick: () => { app.historicoLimite = limit + 200; render(); } }, "Carregar mais")) : null);
    },
  },
  equipe: {  // desenho e leitura em equipe.js
    titulo: "Equipe",
    descricao: "Os coordenadores, quem trabalha com cada um e os cargos do YABook.",
    icone: "relacoes",
    semEstado: true,
    foraDoMenu: () => !app.estado?.tela_equipe,  // a versão instalada ainda não tem a lista de cargos
    render: () => (SNAPSHOT ? emptyState("Equipe indisponível", "A equipe aparece só no painel local do Tasks.") : window.Equipe.render()),
  },
  mapa: {
    titulo: "Mapa",
    descricao: "Para que serve cada frente, o que faz agora e o que espera por você.",
    icone: "camadas",
    render: (estado) => renderMap(estado),
  },
  testes: {
    titulo: "Testes",
    descricao: "O que está sendo testado, o que o último teste concluiu, quem testa e o que vem depois.",
    icone: "alvo",
    semEstado: true,
    esperando: () => Testes.lendo(),
    render: () => (SNAPSHOT ? emptyState("Testes indisponíveis", "Os testes aparecem só no painel local do Tasks.") : Testes.render()),
  },
  metricas: {
    titulo: "Análises",
    descricao: "Métricas dos resumos diários de cada máquina e as revisões do YABook (plan retro).",
    icone: "grafico",
    parte: () => pref("analises.aba", "metricas"),  // período, máquina e revisão ficam na tela enquanto leem
    async render() {
      if (pref("analises.aba", "metricas") === "revisoes") return renderReviews();
      const days = pref("metricas.dias", "7");
      const machine = pref("metricas.maquina", "");
      let data;
      try {
        data = await api(`/api/metricas?dias=${days}&maquina=${encodeURIComponent(machine)}`);
      } catch (error) {
        return emptyState("Métricas indisponíveis", error.message === "Indisponível na cópia estática"
          ? "As métricas aparecem só no painel local do Tasks." : error.message);
      }
      const fmtNum = (value) => Number(value).toLocaleString("pt-BR", { maximumFractionDigits: 1 });
      const num = (value) => value == null ? "—" : value >= 1e6 ? fmtNum(value / 1e6) + " mi" : value >= 1e3 ? fmtNum(value / 1e3) + " mil" : fmtNum(value);
      const pct = (value) => value == null ? "—" : Math.round(value * 100) + "%";
      const ms = (value) => value >= 1000 ? fmtNum(value / 1000) + " s" : fmtNum(Math.round(value)) + " ms";
      const stat = (label, value, hint) => h("div", { class: "metrica-numero", title: hint || "" }, h("strong", {}, value), h("span", {}, label));
      const bars = (title, items, empty) => {
        const peak = Math.max(1, ...items.map((item) => item.total));
        return h("div", { class: "metrica-lista" }, h("h3", {}, title), items.length
          ? h("ol", {}, items.map((item) => h("li", {},
            item.id ? h("button", { class: "link metrica-nome", type: "button", title: "Abrir " + item.nome, onclick: () => openTask(item.id) }, item.nome)
              : h("span", { class: "metrica-nome", title: item.nome }, item.nome),
            h("span", { class: "metrica-barra", "aria-hidden": "true" }, h("i", { style: `width:${Math.round(item.total / peak * 100)}%` })),
            h("span", { class: "metrica-valor" }, num(item.total)))))
          : h("p", { class: "vazio" }, empty || "Nada no período."));
      };
      const duration = (minutes) => minutes == null ? "—" : minutes < 60 ? `${minutes} min` : (minutes / 60).toLocaleString("pt-BR", { maximumFractionDigits: 1 }) + " h";
      const card = (title, iconName, ...children) => h("section", { class: "metrica-cartao" }, h("h2", {}, icon(iconName), title), ...children);
      const select = (label, key, value, options) => h("label", {}, label + " ", h("select", { onchange: (e) => { setPref(key, e.target.value); render(); } },
        options.map(([v, n]) => h("option", { value: v, selected: v === value }, n))));
      const { tarefas, memoria, plugin, tokens, comandos } = data;
      const origins = Object.entries(tarefas.origem);
      const latency = Object.entries(plugin.latencia_ms).filter(([name]) => ["UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"].includes(name));
      const sizeSyncSources = { hook_issue_create: "hook", branch: "branch", cli_issue_create: "CLI" };
      const sizeSync = Object.entries(plugin.issue_size_sync || {}).flatMap(([source, states]) =>
        Object.entries(states).map(([state, total]) => ({
          nome: `${sizeSyncSources[source] || source} · ${state}`, total,
        })));
      const learned = memoria.aprendizado;
      app.contagem = data.dias;
      return h("section", { class: "metricas" },
        h("div", { class: "filtros" },
          select("Período", "metricas.dias", days, [["7", "7 dias"], ["14", "14 dias"], ["30", "30 dias"], ["90", "90 dias"]]),
          select("Máquina", "metricas.maquina", machine, [["", "Todas"], ...data.maquinas_disponiveis.map((m) => [m, m])]),
          h("span", {}, data.dias ? `${data.dias} ${data.dias === 1 ? "dia" : "dias"} com dados, de ${fmtDate(data.de)} a ${fmtDate(data.ate)}` : "")),
        !data.dias ? emptyState("Sem métricas no período", "Os resumos diários aparecem ao fim dos turnos com o hook do YABook ativo.")
          : h("div", { class: "metricas-grade" },
            card("Tarefas", "tarefa",
              h("div", { class: "metrica-numeros" }, stat("horas capturadas", fmtNum(tarefas.horas)), stat("rodadas", num(tarefas.rodadas))),
              bars("Ações no quadro", tarefas.acoes),
              tarefas.lembretes?.agente ? h("div", { class: "metrica-numeros" },
                stat("lembretes entregues ao $n", num(tarefas.lembretes.agente.entregues),
                  tarefas.lembretes.agente.horas_ate_entrega == null ? "" : `mediana de ${fmtNum(tarefas.lembretes.agente.horas_ate_entrega)} h até a entrega`),
                stat("sem entrega há 7 dias", num(tarefas.lembretes.agente.sem_entrega_7_dias))) : null,
              h("div", { class: "metrica-lista" }, h("h3", {}, "Pedidas × espontâneas"), origins.length
                ? h("ul", {}, origins.map(([kind, values]) => h("li", {}, h("span", { class: "metrica-nome" }, kind),
                  h("span", { class: "metrica-valor" }, `${values.pedida || 0} pedidas · ${values.espontanea || 0} espontâneas`))))
                : h("p", { class: "vazio" }, "Nenhum anexo, anotação, link ou reestimativa."))),
            card("Memória", "camadas",
              h("div", { class: "metrica-numeros" }, stat("registros injetados", num(memoria.injetados)), stat("usados", num(memoria.usados)),
                stat("taxa de uso", pct(memoria.taxa_de_uso), memoria.uso_por_sinal ? `${num(memoria.uso_por_sinal.citado)} citados · ${num(memoria.uso_por_sinal.consulta)} consultados · ${num(memoria.uso_por_sinal.acao)} pelas ações` : ""),
                stat("prompts com memória", `${num(memoria.prompts_com_memoria)}/${num(memoria.prompts)}`)),
              memoria.qualidade ? h("div", { class: "metrica-numeros" }, stat("aprendidos há 14 dias", num(memoria.qualidade.criados)),
                stat("reusados depois", pct(memoria.qualidade.reuso)), stat("corrigidos", num(memoria.qualidade.corrigidos)),
                stat("removidos", num(memoria.qualidade.removidos)),
                stat("propostas paradas", memoria.propostas_antigas == null ? "—" : num(memoria.propostas_antigas), "Pendentes de revisão há mais de 7 dias")) : null,
              h("div", { class: "metrica-numeros" }, stat("aprendizados aplicados", num(learned.aplicadas)), stat("descartados", num(learned.descartadas)),
                stat("automáticos", num(learned.por_modo.automatico || 0)), stat("pedidos", num(learned.por_modo.pedido || 0))),
              memoria.faxina ? h("div", { class: "metrica-numeros" },
                stat("frios sugeridos", num(memoria.faxina.sugeridos), "Registros frios que a faxina sugeriu arquivar"),
                stat("arquivados", num(memoria.faxina.arquivados)), stat("recusados", num(memoria.faxina.recusados)),
                stat("restaurados", num(memoria.faxina.restaurados), "Arquivados na faxina que voltaram ao estado ativo")) : null),
            card("Plugin", "cadeado",
              h("div", { class: "metrica-numeros" }, stat("eventos do hook", num(plugin.eventos)), stat("erros", num(plugin.erros)),
                ...latency.map(([name, v]) => stat(`p95 ${name}`, ms(v.p95), `p50 ${ms(v.p50)} em ${v.n} execuções`))),
              bars("Bloqueios por regra", plugin.bloqueios, "Nenhum bloqueio."),
              bars("Liberados logo depois", plugin.liberados, "Nenhum bloqueio liberado."),
              bars("Atritos", plugin.atritos, "Nenhum atrito registrado."),
              plugin.correcoes ? h("div", { class: "metrica-numeros" },
                stat("correções da pessoa", num(plugin.correcoes.pessoa), "Mensagens da pessoa que apontam erro do agente"),
                stat("autocorreções", num(plugin.correcoes.agente), "Erros que o agente reconheceu antes de a pessoa apontar"),
                stat("reconhecidas pelo agente", pct(plugin.correcoes.agente_pct)),
                stat("correções por 100 mensagens", plugin.correcoes.por_100_mensagens == null ? "—" : fmtNum(plugin.correcoes.por_100_mensagens), "Intervenções da pessoa a cada 100 mensagens"),
                stat("reflexão nas correções", pct(plugin.correcoes.reflexao_pct),
                    `${num(plugin.correcoes.reflexoes ?? 0)} de ${num(plugin.correcoes.pessoa)} turnos com causa e ajuste`),
                stat("reincidências", num(plugin.correcoes.reincidencias ?? 0), "Correções parecidas com outra dos últimos 30 dias"),
                stat("taxa de reincidência", pct(plugin.correcoes.reincidencia_pct))) : null,
              bars("Sincronização de Size por caminho", sizeSync, "Nenhuma sincronização registrada.")),
            card("Tokens", "alvo",
              h("div", { class: "metrica-numeros" }, stat("turnos", num(tokens.turnos)), stat("requisições", num(tokens.requisicoes)),
                stat("cache lido", num(tokens.cache_leitura)), stat("saída", num(tokens.saida)),
                stat("contexto injetado", tokens.contexto_injetado_pct == null ? "—" : tokens.contexto_injetado_pct.toLocaleString("pt-BR", { maximumFractionDigits: 2 }) + "%", "Estimativa do contexto injetado sobre a entrada real"),
                stat("resposta mediana", tokens.resposta && tokens.resposta.mediana != null ? num(tokens.resposta.mediana) : "—", "Caracteres da resposta final; p90 " + (tokens.resposta && tokens.resposta.p90 != null ? num(tokens.resposta.p90) : "—"))),
              bars("Por tarefa", tokens.por_tarefa.map((item) => {
                const task = app.estado.tarefas.find((t) => t.id === item.nome);
                return { nome: task ? task.titulo : item.nome, total: item.total, id: task ? task.id : null };
              }))),
            card("Comandos", "editar",
              h("div", { class: "metrica-numeros" }, stat("usos", num(comandos.total))),
              bars("Mais usados", comandos.mais_usados, "Nenhum comando $yabook no período.")),
            data.issues ? card("Issues entregues", "tarefa",
              h("div", { class: "metrica-numeros" }, stat("concluídas", num(data.issues.issues)),
                stat("trocas de agente", num(data.issues.trocas), `${num(data.issues.retomadas)} com task retomar`),
                stat("só com o aviso", data.issues.trocas_so_aviso_pct == null ? "—" : data.issues.trocas_so_aviso_pct + "%", "Trocas em que o aviso de retomada bastou"),
                stat("com anexo", `${num(data.issues.com_anexo)}/${num(data.issues.issues)}`, "Issues concluídas com anexo em algum card da árvore"),
                stat("com anotação", `${num(data.issues.com_anotacao)}/${num(data.issues.issues)}`, "Issues concluídas com anotação em algum card da árvore")),
              data.issues.tempos ? h("div", { class: "metrica-numeros" }, ...[["ciclo", "ciclo até o merge"], ["ate_inicio", "até o início"], ["desenvolvimento", "início ao PR"], ["revisao", "PR ao merge"]]
                .map(([key, label]) => [label, data.issues.tempos[key]]).filter(([, t]) => t && t.n)
                .map(([label, t]) => stat(label, duration(t.mediana), `mediana; p90 ${duration(t.p90)} em ${t.n} issues`))) : null,
              h("div", { class: "metrica-numeros" }, ...Object.entries(data.issues.por_size).map(([size, g]) =>
                stat(`Size ${size}`, g.horas_mediana == null ? "—" : fmtNum(g.horas_mediana) + " h", `${g.n} issues; mediana de ${g.tokens_mediana == null ? "—" : num(g.tokens_mediana)} tokens em ${g.com_tokens} com tokens`))),
              bars("Mais caras (tokens)", data.issues.mais_caras.map((row) => ({ nome: `@${row.numero} ${row.titulo}`, total: row.tokens, id: row.id })), "Nenhuma issue concluída no período.")) : null,
            data.fluxo ? card("Aderência ao fluxo", "check",
              h("div", { class: "metrica-numeros" },
                stat("fluxo completo", pct(data.fluxo.completas_pct), `${num(data.fluxo.completas)} de ${num(data.fluxo.entregas)} PRs integrados`),
                stat("PRs integrados", num(data.fluxo.entregas)),
                stat("bypass", num(data.fluxo.bypass), "Ajustes pontuais via bypass; contam à parte, sem virar falha")),
              bars("Passos pulados", data.fluxo.pulados, "Nenhum passo pulado no período."),
              h("p", { class: "vazio" }, `Retrato do GitHub de ${fmtDate(data.fluxo.atualizado)}; atualize com yabook metricas --atualizar.`)) : null,
            data.retro ? card("Próxima retro", "check",
              h("div", { class: "metrica-numeros" },
                stat("entregas desde a última", `${num(data.retro.entregas)} de ${num(data.retro.minimo_entregas)}`, `PRs de ${data.retro.repo} integrados depois da cobertura da retro ${data.retro.ultima.slice(0, 10)}`),
                stat("dias desde a última", `${num(data.retro.dias)} de ${num(data.retro.minimo_dias)}`),
                stat("situação", data.retro.pronta ? "pronta" : "aguardando", "A retro fica pronta quando os dois mínimos são atingidos; rodar antes continua permitido"))) : null));
    },
  },
};
// Fila de trabalhos que rodam sozinhos: a tela grava pedidos e o programa da fila confirma (`work_queue.py`).
// Nada aparece como feito antes da confirmação.
const QUEUE_STATES = { rodando: ["Rodando", "blue"], parado: ["Parado", "yellow"], "espera ok": ["Espera ok", "orange"], falhou: ["Falhou", "red"],
  agendado: ["Agendado", "gray"], segurado: ["Segurado", "purple"], terminado: ["Terminado", "green"] };
const QUEUE_GROUPS = [["Rodando", ["rodando", "parado"]], ["Esperando o seu ok", ["espera ok"]], ["Falharam", ["falhou"]],
  ["Esperando a vez", ["agendado", "segurado"]], ["Terminados", ["terminado"]]];
const QUEUE_ACTIONS = { ligar: "Ligar", terminar: "Terminar os atuais e pausar", "parar tudo": "Parar tudo agora", vagas: "Trabalhos ao mesmo tempo",
  parar: "Parar", continuar: "Continuar", "rodar agora": "Rodar agora", subir: "Subir", segurar: "Segurar", soltar: "Soltar" };
const QUEUE_MODES = { ligada: "Ligada", terminando: "Terminando os atuais, sem abrir novos", parada: "Parada. Cada trabalho continua de onde estava" };

function queueClock(iso) {
  const date = new Date(iso);
  if (!iso || Number.isNaN(date.getTime())) return "";
  const time = date.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  return date.toDateString() === new Date().toDateString() ? time : `${date.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" })} ${time}`;
}

function queueActions(job, jobs) {
  if (job.situacao === "rodando") return ["parar"];
  if (job.situacao === "parado") return ["continuar"];
  if (job.situacao === "segurado") return ["soltar"];
  if (job.situacao !== "agendado") return [];
  const first = jobs.find((item) => item.situacao === "agendado" && (item.grupo || "") === (job.grupo || "")) === job;
  return ["rodar agora", ...(first ? [] : ["subir"]), "segurar"];
}

// O último pedido de um trabalho, das vagas ou da fila inteira (sem alvo).
function queueRequest(data, target) {
  return data.pedidos.filter((item) => (item.trabalho || (item.acao === "vagas" ? "vagas" : "")) === target).pop() || null;
}

function queueWaiting(request) {
  return Boolean(request) && !["cumprido", "recusado"].includes(request.situacao);
}

function queueRequestText(request, program) {
  const detail = request.detalhe ? `: ${request.detalhe}` : "";
  const state = request.situacao === "cumprido" ? `cumprido às ${queueClock(request.respondido_em)}${detail}`
    : request.situacao === "recusado" ? `recusado${detail || " pelo programa"}`
    : request.situacao === "recebido" ? `recebido, ainda não cumprido${detail}`
    : program === "ligado" ? "enviado, o programa ainda não leu"
    : `enviado, mas o programa está ${program === "desligado" ? "desligado" : "sem sinal"} e só lê quando voltar`;
  return `${QUEUE_ACTIONS[request.acao] || request.acao}: ${state}`;
}

function queueProgramText(data) {
  if (data.programa === "desligado") return `Programa desligado. Última situação: ${queueClock(data.gravada)}`;
  if (data.programa === "sem sinal") return data.gravada ? `Sem sinal do programa desde ${queueClock(data.gravada)}. Esta é a última situação recebida`
    : "Sem sinal do programa, e a última situação não pôde ser lida";
  return QUEUE_MODES[data.modo] || "Ligada";
}

function queueUsage(name, window) {
  const renews = window?.renova ? new Date(typeof window.renova === "number" ? window.renova * 1000 : window.renova) : null;
  const expired = renews && renews <= new Date(), known = typeof window?.pct === "number" && !expired;
  return h("div", { class: "fila-numero" }, h("span", {}, name),
    h("strong", {}, known ? percent(window.pct) : expired ? "Já renovou" : "Sem dados"),
    known ? h("div", { class: "uso-barra", "aria-hidden": "true" }, h("i", { style: `width:${Math.min(100, window.pct)}%` })) : null,
    h("small", {}, known && renews ? `usado · renova ${queueClock(renews.toISOString())}` : known ? "usado" : expired ? "sem leitura nova" : ""));
}

function queueTask(job) {
  return job.card ? app.estado?.tarefas.find((task) => task.id === job.card || (task.numero && `@${task.numero}` === job.card)) : null;
}

// Situações dos trabalhos ligados a um card, para o filtro do Quadro.
function queueStates(task) {
  return (app.fila?.data?.trabalhos || []).filter((job) => job.card && (job.card === task.id || job.card === `@${task.numero}`)).map((job) => job.situacao);
}

function inQueueFilter(task, value) {
  const states = value ? queueStates(task) : [];
  return !value || (value === "*" ? states.length > 0 : states.includes(value));
}

function createQueue() {
  const head = h("div", { class: "fila-topo" }), usage = h("div", { class: "fila-usos" }), lists = h("div", { class: "fila-listas" });
  const slots = h("input", { id: "fila-vagas", type: "number", min: "1", step: "1", required: true, inputmode: "numeric" });
  const slotsNow = h("small", {});
  // Formulário fixo: a atualização automática não apaga o número que a pessoa está digitando.
  const form = h("form", { class: "fila-numero", onsubmit: (event) => { event.preventDefault(); sendQueue("vagas", { vagas: Number(slots.value) }); } },
    h("label", { for: "fila-vagas" }, "Trabalhos ao mesmo tempo"),
    h("div", { class: "fila-vagas" }, slots, h("button", { class: "botao", type: "submit" }, "Aplicar")), slotsNow);
  const now = h("div", {}), empty = h("div", {}), body = h("div", { hidden: true }, head, h("div", { class: "fila-numeros" }, usage, form), lists);
  app.fila = { ...(app.fila || {}), node: h("section", { class: "fila", "aria-label": "Fila de trabalhos" }, now, empty, body), now, head, usage, lists, slots, slotsNow, empty, body };
}

async function loadQueue(redraw = true) {
  if (SNAPSHOT) return;
  const state = app.fila = app.fila || {}, request = state.request = (state.request || 0) + 1;
  try {
    const data = await chatRequest("/api/fila");
    if (request !== state.request) return;
    for (const item of data.pedidos) {
      const known = state.data?.pedidos.find((old) => old.id === item.id);
      if (known && known.situacao !== item.situacao && currentView() === "fila") announce(queueRequestText(item, data.programa));
    }
    state.data = data;
    state.error = null;
  } catch (error) {
    if (request !== state.request) return;
    state.error = error.message;
  }
  const mark = JSON.stringify((state.data?.trabalhos || []).map((job) => [job.card, job.situacao]).concat([[state.data?.programa]]));
  const changed = mark !== state.mark;
  state.mark = mark;
  if (!redraw || !app.estado) return;
  if (currentView() === "fila") drawQueue();
  else if (currentView() === "quadro" && changed && !app.editando) await render();
}

async function sendQueue(action, extra = {}) {
  try {
    const item = await chatRequest("/api/fila", { id: crypto.randomUUID(), acao: action, ...extra });
    announce(queueRequestText(item, app.fila.data?.programa));
  } catch (error) {
    announce("O pedido não foi enviado: " + error.message);
  }
  await loadQueue();
}

function queueButton(action, request, { target = "", name = "", primary = false } = {}) {
  const waiting = queueWaiting(request) && request.acao === action;
  // aria-disabled no lugar de disabled: o foco do teclado continua no botão enquanto o pedido espera.
  return h("button", { type: "button", class: "botao" + (primary ? " primario" : ""), "data-focus": `${action}:${target}`, "aria-disabled": waiting ? "true" : null,
    "aria-label": name ? `${QUEUE_ACTIONS[action]}: ${name}` : null,
    onclick: () => { if (!waiting) sendQueue(action, target ? { trabalho: target } : {}); } }, QUEUE_ACTIONS[action]);
}

function queueRow(job, data) {
  const [label, color] = QUEUE_STATES[job.situacao] || [job.situacao, "gray"];
  const task = queueTask(job), request = queueRequest(data, job.id), name = job.titulo || job.id;
  const waiting = ["agendado", "segurado"].includes(job.situacao);
  // Um pedido posterior para a fila inteira pode desfazer este: o botão volta a aceitar o clique.
  const whole = queueRequest(data, ""), replaced = queueWaiting(whole) && data.pedidos.indexOf(whole) > data.pedidos.indexOf(request);
  const facts = [job.grupo, job.etapa, job.desde ? `começou às ${queueClock(job.desde)}` : null, job.fim ? `terminou às ${queueClock(job.fim)}` : null].filter(Boolean).join(" · ");
  return h("li", { class: "fila-linha" },
    h("div", { class: "fila-nome" },
      h("div", { class: "fila-titulo" }, task ? h("button", { class: "link", type: "button", "data-focus": "card:" + job.id, "aria-label": `Abrir o card de ${name}`,
        onclick: () => openTask(task.id) }, task.numero ? `@${task.numero}` : "Card") : null, h("span", {}, name)),
      facts || job.sinal ? h("small", {}, facts, job.sinal && !waiting && job.situacao !== "terminado" ? [facts ? " · " : "", "último sinal ",
        h("span", { "data-agente-ts": job.sinal, title: when(job.sinal) }, agentAgo(job.sinal))] : null) : null,
      job.detalhe ? h("small", {}, job.detalhe) : null,
      request ? h("small", { class: "fila-pedido " + request.situacao }, queueRequestText(request, data.programa)) : null),
    pill(label, color),
    h("div", { class: "fila-botoes" }, queueActions(job, data.trabalhos).map((action) => queueButton(action, replaced ? null : request, { target: job.id, name })),
      job.conversa ? h("button", { type: "button", class: "botao", "data-focus": "conversa:" + job.id, "aria-label": `Ver conversa: ${name}`,
        onclick: () => openQueueChat(job) }, "Ver conversa") : null));
}

// O mesmo retrato do comando `yabook_estado.py`: quem trabalha agora e quantos agentes ainda cabem, com a conta à vista.
function workingFacts(agent) {
  const minutes = agent.minutos, hours = Math.floor(minutes / 60);
  return [agent.etapa, minutes == null ? "sem hora de início" : minutes < 60 ? `há ${minutes} min` : `há ${hours} h ${String(minutes % 60).padStart(2, "0")}`,
    agent.origem === "fila" ? `fila ${agent.fila}` : agentName(agent.origem), agent.sinal_min >= 5 ? `sem sinal há ${agent.sinal_min} min` : null].filter(Boolean).join(" · ");
}

function drawWorking(data, absent) {
  const now = data.agora;
  if (!now.ligado) return null;
  if (now.erro) return h("div", { class: "aviso erro", role: "alert" }, "Não foi possível ler quem trabalha agora: " + now.erro);
  // Os trabalhos da fila desta tela já aparecem em Rodando, com os botões.
  const others = now.agentes.filter((agent) => !agent.na_tela);
  const box = (name, value, note) => h("div", { class: "fila-numero" }, h("span", {}, name), h("strong", {}, value), note ? h("small", {}, note) : null);
  const silent = now.filas.filter((queue) => queue.programa === "sem sinal").map((queue) => queue.nome);
  return [h("div", { class: "fila-agora" },
      box("Trabalhando agora", String(now.agentes.length), silent.length ? `sem sinal da fila ${silent.join(", ")}` : null),
      box("Ainda cabem", now.cabem == null ? "Não sei" : String(now.cabem), now.conta),
      box("Memória livre", now.memoria_livre_gb == null ? "Sem dados" : `${String(now.memoria_livre_gb).replace(".", ",")} GB`),
      absent ? [queueUsage("Limite de 5 horas", now.uso.five_hour), queueUsage("Limite da semana", now.uso.seven_day)] : null),
    others.length ? h("section", { class: "caixa", "aria-label": "Trabalhando agora" },
      h("header", {}, h("h2", {}, absent ? "Trabalhando agora" : "Trabalhando fora desta fila"), h("span", { class: "contador" }, String(others.length))),
      h("ul", {}, others.map((agent) => h("li", { class: "fila-linha" }, h("div", { class: "fila-nome" },
        h("div", { class: "fila-titulo" }, h("span", {}, agent.titulo)), h("small", {}, workingFacts(agent))))))) : null];
}

function drawQueue() {
  const state = app.fila, data = state.data;
  if (!state.node) return;
  const absent = !data || (data.programa === "ausente" && !data.trabalhos.length);
  state.body.hidden = absent;
  fill(state.now, data?.agora ? drawWorking(data, absent) : null);
  fill(state.empty, state.error ? h("div", { class: "aviso erro", role: "alert" }, "Não foi possível atualizar a fila: " + state.error) : null,
    !data && !state.error ? loadingState() : absent && data ? (data.agora?.filas?.length
      ? h("p", { class: "vazio" }, "A fila desta máquina ainda não aceita pedidos por aqui: a tela só mostra o que ela está fazendo.")
      : emptyState("Nenhuma fila neste computador", "Os trabalhos aparecem aqui quando o programa da fila rodar nesta máquina.")) : null);
  if (absent) return;
  const focused = state.node.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
  const request = queueRequest(data, ""), alive = data.programa === "ligado";
  fill(state.head, h("div", { class: "fila-estado" }, h("strong", { class: alive ? null : "fila-sem-sinal" }, alive ? null : icon("alerta"), queueProgramText(data)),
      request ? h("small", { class: "fila-pedido " + request.situacao }, queueRequestText(request, data.programa)) : null),
    h("div", { class: "fila-botoes" }, queueButton("ligar", request, { primary: !alive || data.modo !== "ligada" }), queueButton("terminar", request), queueButton("parar tudo", request)));
  fill(state.usage, queueUsage("Limite de 5 horas", data.uso?.five_hour), queueUsage("Limite da semana", data.uso?.seven_day));
  if (!state.slots.value && data.vagas && document.activeElement !== state.slots) state.slots.value = data.vagas;
  const slots = queueRequest(data, "vagas");
  state.slotsNow.textContent = (data.vagas ? `Agora: ${data.vagas}` : "Agora: sem número definido") + (slots ? ` · ${queueRequestText(slots, data.programa)}` : "");
  const opened = state.lists.querySelector("details")?.open;
  const known = QUEUE_GROUPS.flatMap(([, states]) => states);
  fill(state.lists, QUEUE_GROUPS.map(([title, states]) => {
    const jobs = data.trabalhos.filter((job) => states.includes(job.situacao) || (title === "Esperando a vez" && !known.includes(job.situacao)));
    if (!jobs.length && !["Rodando", "Esperando a vez"].includes(title)) return null;
    const rows = jobs.length ? h("ul", {}, jobs.map((job) => queueRow(job, data))) : h("p", { class: "vazio" }, "Nenhum trabalho");
    const count = h("span", { class: "contador" }, String(jobs.length));
    return title === "Terminados" ? h("details", { class: "caixa", open: opened }, h("summary", { "data-focus": "terminados" }, h("h2", {}, title), count), rows)
      : h("section", { class: "caixa", "aria-label": title }, h("header", {}, h("h2", {}, title), count), rows);
  }));
  // O botão usado pode ter saído da linha: o foco fica no trabalho, e não volta ao começo da página.
  if (focused && !document.activeElement?.dataset?.focus) {
    const nodes = [...state.node.querySelectorAll("[data-focus]")], target = focused.slice(focused.indexOf(":") + 1);
    (nodes.find((node) => node.dataset.focus === focused) || (target && nodes.find((node) => node.dataset.focus.endsWith(":" + target) && !node.dataset.focus.startsWith("card:"))))?.focus({ preventScroll: true });
  }
  const chat = state.chat;
  if (chat?.body.isConnected && !document.getElementById("painel").hidden) {
    chat.chat.estado = data.trabalhos.find((job) => job.id === chat.key)?.situacao === "rodando" ? "trabalhando" : "terminou";
    loadChatMessages(chat);
  }
}

function openQueueChat(job) {
  if (!leaveCard()) return;
  const view = createChatColumn(job.id);
  view.chat = { agente: job.agente || "claude", conversa: job.conversa, estado: job.situacao === "rodando" ? "trabalhando" : "terminou" };
  app.fila.chat = view;
  showPanel(h("h2", {}, "Conversa: " + (job.titulo || job.id)), h("div", { class: "fila-conversa" }, view.body));
  loadChatMessages(view);
}

// Anotações (#778): lista à esquerda e uma anotação aberta; cada salvamento vira uma versão na base (`anotacoes/`).
function createNotes() {
  const list = h("ul", { class: "anotacoes-itens" });
  const editor = h("div", { class: "caixa anotacao-editor" });
  app.notas = { itens: [], aberta: null, lista: list, editor, node: h("section", { class: "anotacoes" },
    h("div", { class: "anotacoes-lista" },
      h("button", { class: "botao", type: "button", onclick: () => { if (leaveNote()) { editNote(null); app.notas.nome.focus(); } } }, "Nova anotação"), list),
    editor) };
  editNote(null);
}

async function postNote(body) {
  const response = await sendWrite("/api/anotacoes", { method: "POST",
    headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN }, body: JSON.stringify(body) });
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(result.error || response.statusText), { status: response.status });
  return result;
}

function noteDirty() {
  const notes = app.notas;
  return Boolean(notes) && (notes.nome.value !== (notes.aberta?.nome || "") || notes.texto.value !== (notes.aberta?.texto || ""));
}

function leaveNote() {
  return !noteDirty() || window.confirm("Descartar o texto não salvo desta anotação?");
}

async function loadNotes() {
  const notes = app.notas;
  const request = notes.pedido = (notes.pedido || 0) + 1;
  const items = (await api("/api/anotacoes")).anotacoes;
  if (notes !== app.notas || request !== notes.pedido) return;
  notes.itens = items;
  drawNotesList();
  if (currentView() === "anotacoes") document.getElementById("contagem").textContent = String(app.contagem);
  // Alterada ou excluída em outra aba ou máquina: acompanha, menos com texto pendente.
  const open = notes.aberta, current = open && items.find((item) => item.id === open.id);
  if (!open || notes.salvando || current?.revisao === open.revisao || noteDirty()) return;
  if (current) await openNote(open.id);
  else editNote(null);
}

function drawNotesList() {
  const notes = app.notas;
  const search = (app.busca || "").trim().toLocaleLowerCase("pt-BR");
  const rows = notes.itens.filter((item) => !search || `${item.nome}\n${item.texto}`.toLocaleLowerCase("pt-BR").includes(search));
  app.contagem = rows.length;
  fill(notes.lista, rows.length ? rows.map((item) => h("li", {},
    h("button", { class: "anotacao-item", type: "button", "aria-current": item.id === notes.aberta?.id ? "true" : null,
      onclick: () => { if (leaveNote()) openNote(item.id).catch((error) => announce(error.message)); } },
      h("strong", {}, item.nome),
      h("span", { class: "vazio" }, `${when(item.atualizada)} · ${item.versoes} ${item.versoes === 1 ? "versão" : "versões"}`))))
    : h("li", { class: "vazio" }, search ? "Nenhuma anotação com essa busca." : "Nenhuma anotação ainda."));
}

async function openNote(id) {
  const notes = app.notas;
  const request = notes.abertura = (notes.abertura || 0) + 1;
  const typed = [notes.nome.value, notes.texto.value];
  const note = await api("/api/anotacao/" + encodeURIComponent(id));
  // Outra anotação pedida, ou texto digitado durante a leitura: mantém o que está na tela.
  if (request !== notes.abertura || notes.nome.value !== typed[0] || notes.texto.value !== typed[1]) return;
  editNote(note);
}

function editNote(note) {
  const notes = app.notas;
  notes.abertura = (notes.abertura || 0) + 1;
  notes.aberta = note;
  notes.nome = h("input", { type: "text", maxlength: "80", required: true, autocomplete: "off", oninput: noteChanged });
  notes.texto = h("textarea", { rows: "16", maxlength: "100000", required: true, oninput: noteChanged });
  notes.nome.value = note?.nome || "";
  notes.texto.value = note?.texto || "";
  notes.salvar = h("button", { class: "botao primario", type: "submit" }, icon("salvar"), "Salvar");
  notes.excluir = h("button", { class: "botao", type: "button", onclick: removeNote }, "Excluir");
  notes.versoes = h("div", { class: "anotacao-versoes" });
  fill(notes.editor, h("form", { onsubmit: (event) => { event.preventDefault(); saveNote(notes.nome.value, notes.texto.value); } },
    h("label", { class: "campo" }, "Nome", notes.nome),
    h("label", { class: "campo" }, "Texto", notes.texto),
    h("div", { class: "anotacao-acoes" }, notes.salvar, notes.excluir)), notes.versoes);
  noteSaved();
}

function noteChanged() {
  app.notas.salvar.disabled = Boolean(app.notas.salvando) || !noteDirty();
}

// Atualiza o que depende da versão gravada sem recriar os campos em edição.
function noteSaved() {
  const notes = app.notas, versions = notes.aberta?.versoes || [];
  notes.excluir.hidden = !notes.aberta;
  fill(notes.versoes, versions.length ? h("h3", {}, "Versões") : null, versions.map((version, index) => {
    const current = index === versions.length - 1;
    return h("details", { class: "anotacao-versao" },
      h("summary", {}, `Versão ${index + 1}`, h("span", { class: "vazio" }, [when(version.ts), version.maquina].filter(Boolean).join(" · ")),
        current ? h("span", { class: "selo neutro" }, "atual") : null),
      version.nome !== notes.aberta.nome ? h("p", { class: "vazio" }, "Nome: " + version.nome) : null,
      h("pre", {}, version.texto),
      current ? null : h("button", { class: "botao pequeno", type: "button",
        onclick: () => { if (leaveNote()) saveNote(notes.aberta.nome, version.texto, true); } }, "Restaurar esta versão"));
  }).reverse());
  noteChanged();
  drawNotesList();
}

async function saveNote(nome, texto, restore = false) {
  const notes = app.notas, open = notes.aberta, fields = notes.texto;
  if (notes.salvando) return;
  notes.salvando = true;
  noteChanged();
  try {
    const typed = [notes.nome.value, notes.texto.value];
    const saved = await postNote({ acao: "salvar", id: open?.id, revisao: open?.revisao, nome, texto });
    if (notes.texto === fields) {  // a mesma anotação continua aberta
      notes.aberta = saved;
      // O que foi digitado durante a gravação fica na tela, ainda por salvar.
      if (notes.nome.value === typed[0]) notes.nome.value = saved.nome;
      if (restore && notes.texto.value === typed[1]) notes.texto.value = saved.texto;
    }
    announce(restore ? "Versão restaurada." : "Anotação salva.");
  } catch (error) {
    if (error.status === 409 && notes.texto === fields) {
      const latest = await api("/api/anotacao/" + encodeURIComponent(open.id)).catch(() => null);
      if (latest && notes.texto === fields) notes.aberta = latest;
      announce("A anotação mudou em outro lugar. Salve de novo para criar uma versão com o seu texto; a outra fica em Versões.");
    } else announce("Anotação não salva: " + error.message);
  } finally {
    notes.salvando = false;
    noteSaved();
  }
  loadNotes().catch(() => {});
}

async function removeNote() {
  const notes = app.notas, open = notes.aberta;
  if (notes.salvando || !window.confirm(`Excluir a anotação "${open.nome}" e todas as versões?`)) return;
  try {
    await postNote({ acao: "excluir", id: open.id, revisao: open.revisao });
  } catch (error) {
    announce("Anotação não excluída: " + error.message);
    return;
  }
  if (notes.aberta?.id === open.id) editNote(null);
  announce("Anotação excluída.");
  loadNotes().catch(() => {});
}

// Ordem inicial do menu: as fixas primeiro, depois o que fica em "Mais telas" (#930).
const DEFAULT_PINNED = ["quadro", "semana", "conversas", "ficha", "documentos"];
const ORDER = [...DEFAULT_PINNED, "agentes", "anotacoes", "prazos", "perguntas", "historico", "metricas", "testes", "materiais", "fila", "equipe", "mapa"];
const inMenu = (name) => ORDER.includes(name) && !VIEWS[name].foraDoMenu?.();

// As fixas ficam no navegador, por computador. Valor ilegível ou tela que não existe mais volta ao padrão ou é ignorada.
function pinnedViews() {
  try {
    const saved = JSON.parse(pref("menu.fixas", "null"));
    if (Array.isArray(saved)) return [...new Set(saved)].filter(inMenu);
  } catch (error) { /* preferência ilegível: usa o padrão */ }
  return DEFAULT_PINNED;
}

function menuOrder() {
  const pinned = pinnedViews();
  return [...pinned, ...ORDER.filter((name) => inMenu(name) && !pinned.includes(name))];
}

// Alt+1 a Alt+0 seguem as dez primeiras telas do menu, na ordem que a pessoa escolheu.
function viewShortcut(index) {
  return index < 10 ? `Alt+${(index + 1) % 10}` : null;
}

function deadlineMonth(iso, delta = 0) {
  const date = new Date(iso.slice(0, 7) + "-01T12:00:00Z");
  date.setUTCMonth(date.getUTCMonth() + delta);
  return date.toISOString().slice(0, 10);
}

function deadlineCalendar(tasks, today) {
  const month = app.prazoMes || deadlineMonth(today);
  const start = new Date(month + "T12:00:00Z");
  const offset = (start.getUTCDay() + 6) % 7;
  const count = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 0)).getUTCDate();
  const groups = new Map();
  for (const task of tasks) {
    if (!groups.has(task.prazo)) groups.set(task.prazo, []);
    groups.get(task.prazo).push(task);
  }
  const showMonth = (value, control) => {
    app.prazoMes = value;
    app.prazoDia = null;
    render().then(() => document.querySelector(`[data-calendar-nav="${control}"]`)?.focus({ preventScroll: true }));
  };
  const selectDay = (day) => {
    app.prazoDia = app.prazoDia === day ? null : day;
    render().then(() => {
      const agenda = document.getElementById("prazos-agenda-titulo");
      agenda?.focus({ preventScroll: true });
      agenda?.scrollIntoView({ block: "nearest" });
    });
  };
  const navigateDay = (event, iso) => {
    const steps = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    if (!(event.key in steps)) return;
    event.preventDefault();
    const next = new Date(iso + "T12:00:00Z");
    next.setUTCDate(next.getUTCDate() + steps[event.key]);
    const day = next.toISOString().slice(0, 10);
    const focus = () => document.querySelector(`[data-calendar-day="${day}"]`)?.focus({ preventScroll: true });
    if (day.slice(0, 7) !== month.slice(0, 7)) {
      app.prazoMes = deadlineMonth(day);
      app.prazoDia = null;
      render().then(focus);
    } else focus();
  };
  const title = start.toLocaleDateString("pt-BR", { month: "long", year: "numeric", timeZone: "UTC" });
  const monthTasks = tasks.filter((t) => t.prazo.slice(0, 7) === month.slice(0, 7)).length;
  return h("section", { class: "calendario caixa", "aria-labelledby": "calendario-mes" },
    h("header", { class: "calendario-topo" },
      h("div", {}, h("h2", { id: "calendario-mes" }, title[0].toUpperCase() + title.slice(1)),
        h("span", { class: "vazio" }, `${monthTasks} prazo${monthTasks === 1 ? "" : "s"} neste mês`)),
      h("div", { class: "calendario-nav" },
        h("button", { class: "botao-icone", type: "button", "aria-label": "Mês anterior", "data-calendar-nav": "anterior", onclick: () => showMonth(deadlineMonth(month, -1), "anterior") }, "‹"),
        h("button", { class: "botao", type: "button", "data-calendar-nav": "hoje", onclick: () => showMonth(deadlineMonth(today), "hoje") }, "Hoje"),
        h("button", { class: "botao-icone", type: "button", "aria-label": "Próximo mês", "data-calendar-nav": "proximo", onclick: () => showMonth(deadlineMonth(month, 1), "proximo") }, "›"))),
    h("div", { class: "calendario-semana", "aria-hidden": "true" }, ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"].map((day) => h("span", {}, day))),
    h("div", { class: "calendario-grade", role: "group", "aria-label": "Dias de " + title },
      Array.from({ length: Math.ceil((offset + count) / 7) * 7 }, (_, index) => {
        const number = index - offset + 1;
        if (number < 1 || number > count) return h("div", { class: "calendario-vazio", "aria-hidden": "true" });
        const day = month.slice(0, 7) + "-" + String(number).padStart(2, "0");
        const due = groups.get(day) || [];
        const label = new Date(day + "T12:00:00Z").toLocaleDateString("pt-BR", { dateStyle: "full", timeZone: "UTC" });
        return h("button", { class: "calendario-dia" + (day === today ? " hoje" : "") + (due.length && day < today ? " atrasado" : ""),
          type: "button", "data-calendar-day": day, "aria-label": `${label}: ${due.length} prazo${due.length === 1 ? "" : "s"}`,
          "aria-current": day === today ? "date" : null, "aria-pressed": String(app.prazoDia === day),
          onclick: () => selectDay(day), onkeydown: (event) => navigateDay(event, day) },
          h("span", { class: "calendario-dia-topo" }, h("time", { datetime: day }, number), due.length ? h("span", { class: "contador" }, due.length) : null),
          h("span", { class: "calendario-tarefas", "aria-hidden": "true" }, due.slice(0, 2).map((task) => h("span", {}, stateIcon(task), h("span", {}, task.titulo))), due.length > 2 ? h("small", {}, `+${due.length - 2}`) : null));
      })));
}

function hours(value) {
  const n = Math.round((value || 0) * 100) / 100;
  return (Number.isInteger(n) ? n : n.toFixed(2).replace(/0$/, "")).toString().replace(".", ",") + "h";
}

function weekday(iso) {
  return ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"][new Date(iso + "T12:00:00").getDay()];
}

// Semana (#927, #965): abas e limites de uso. A tela mostra e avisa; nada trava.
const LONG_DAYS = ["domingo", "segunda", "terça", "quarta", "quinta", "sexta", "sábado"];

function longDay(iso) {
  return LONG_DAYS[new Date(iso.slice(0, 10) + "T12:00:00").getDay()];
}

function weekTabs(current) {
  const tab = (key, name) => h("button", { type: "button", "data-focus": "semana-" + key, "aria-pressed": String(key === current),
    onclick: () => { setPref("semana.aba", key); render(); } }, name);
  return h("div", { class: "semana-abas", role: "group", "aria-label": "Abas da semana" },
    tab("limites", "Limites"), tab("atividade", "Atividade"), tab("rotinas", "Rotinas"));
}

function percent(value) {
  return String(value).replace(".", ",") + "%";
}

// O Codex informa quanto falta e o Claude quanto já usou: cada conta aparece como no aplicativo dela.
function countsDown(account) {
  return /^codex\b/i.test(account.conta);
}

function shown(account, used) {
  return countsDown(account) ? Math.max(0, Math.round((100 - used) * 10) / 10) : used;
}

function shortHour(time) {
  const [hour, minute] = time.split(":");
  return `${Number(hour)}h${minute === "00" ? "" : minute}`;
}

function renewalText(iso, dateless) {
  return `Renova ${longDay(iso)}` + (dateless ? "" : `, ${shortHour(iso.slice(11, 16))}`);
}

function usageWindow(account, name, data, marks) {
  const current = isCurrent(data);
  const expired = data.estado !== "sem_dados" && !current;
  const renews = data.renova && Date.parse(data.renova) > Date.now() ? (marks ? renewalText(data.renova, data.sem_hora) : `Renova às ${shortHour(data.renova.slice(11, 16))}`)
    : expired ? "Já renovou" : null;
  return h("div", { class: "plano-janela" },
    h("div", { class: "plano-conta-topo" }, h("span", {}, name),
      h("span", { title: current ? (countsDown(account) ? `${percent(data.usado)} usado` : `Resta ${percent(data.resta)}`) : null },
        current ? `${percent(shown(account, data.usado))} ${countsDown(account) ? "restante" : "usado"}` : expired ? "Sem leitura nova" : "Sem dados")),
    h("div", { class: "plano-barra " + ((current && data.aviso) || ""), "aria-hidden": "true" },
      current ? h("i", { style: `width:${Math.min(100, shown(account, data.usado))}%` }) : null,
      marks ? [data.desenvolver, data.maximo].map((mark) => h("b", { style: `left:${shown(account, mark)}%` })) : null),
    h("p", {}, renews, renews && data.lido ? " · " : null, readAt(data)));
}

function isCurrent(data) {
  return data.estado === "atual" && Date.parse(data.renova) > Date.now();
}

// Hora da leitura. Passada meia hora ela aparece como antiga, também com a página aberta.
function readAt(data) {
  if (!data.lido) return null;
  const old = data.antiga || Date.now() - Date.parse(data.lido) > 1800000;
  return h("span", { class: old ? "leitura-antiga" : null }, old ? "leitura antiga, de " : "lido às ", clockTime(data.lido), " (",
    h("span", { "data-agente-ts": data.lido, title: when(data.lido) }, agentAgo(data.lido)), ")");
}

function clockTime(iso) {
  const moment = new Date(iso);
  return shortHour(`${moment.getHours()}:${String(moment.getMinutes()).padStart(2, "0")}`);
}

async function changeAccounts(acao, conta) {
  app.contaErro = "";
  try {
    const response = await sendWrite("/api/plano/contas", { method: "POST",
      headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN }, body: JSON.stringify({ acao, conta }) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || response.statusText);
    if (acao === "adicionar") app.contaNova = "";
    app.planoContas = result.contas;
  } catch (error) { app.contaErro = error.message; }
  document.querySelector(".plano-painel")?.replaceWith(accountsPanel(app.planoContas));  // os avisos vêm na atualização do quadro
}

function accountCard(account) {
  return h("section", { class: "plano-conta" },
    h("div", { class: "plano-conta-topo" }, h("strong", {}, account.nome),
      h("button", { class: "link", type: "button", "aria-label": "Remover a conta " + account.nome,
        onclick: () => { if (window.confirm(`Remover ${account.nome} da lista? Adicionar de novo com o mesmo nome traz as leituras de volta.`)) changeAccounts("remover", account.conta); } }, "Remover")),
    usageWindow(account, "Semana", account, true), usageWindow(account, "5 horas", account.curta, false));
}

function accountsPanel(accounts) {
  const same = new Set(accounts.map((item) => `${item.desenvolver}/${item.maximo}`)).size === 1;
  const summary = accounts.map((item) => `${item.nome} ${isCurrent(item) ? percent(shown(item, item.usado)) + (countsDown(item) ? " restante" : " usado") : "sem dados"}`).join(" · ");
  const marks = (item) => `${percent(shown(item, item.desenvolver))} para de desenvolver, ${percent(shown(item, item.maximo))} troca de conta`;
  const down = accounts.find(countsDown), up = accounts.find((item) => !countsDown(item));
  const form = h("form", { class: "plano-conta-nova", onsubmit: (event) => { event.preventDefault(); changeAccounts("adicionar", app.contaNova || ""); } },
    h("input", { type: "text", maxlength: 40, required: true, placeholder: "Nome da conta", "aria-label": "Nome da nova conta", "data-focus": "conta-nova",
      value: app.contaNova || "", oninput: (event) => { app.contaNova = event.target.value; } }),
    h("button", { class: "botao", type: "submit" }, "Adicionar conta"));
  return h("details", { class: "ficha-detalhes plano-painel", open: pref("semana.contas", "0") === "1",
    ontoggle: (event) => setPref("semana.contas", event.currentTarget.open ? "1" : "0") },
    h("summary", {}, icon("historico"), h("span", {}, "Contas e limites"), h("span", { class: "ficha-detalhes-meta" }, summary || "nenhuma conta")),
    h("div", { class: "ficha-detalhes-corpo" },
      h("div", { class: "plano-contas" }, accounts.map(accountCard)),
      accounts.length ? h("p", { class: "plano-marcas" }, same ? "Marcas da semana: " + [up ? marks(up) : null, down ? `no Codex, restando ${marks(down)}` : null].filter(Boolean).join("; ")
        : "Marcas da semana: a primeira para de desenvolver, a segunda troca de conta") : null,
      form, app.contaErro ? h("p", { class: "plano-erro", role: "alert" }, app.contaErro) : null));
}

function accountWarning(account) {
  if (!account.aviso || Date.parse(account.renova) <= Date.now()) return null;
  const crossed = (mark) => `${account.nome} ${countsDown(account) ? "tem menos de" : "passou de"} ${percent(shown(account, mark))}${countsDown(account) ? " restantes" : ""}`;
  return h("p", { class: "plano-aviso " + account.aviso, role: "status" }, account.aviso === "maximo"
    ? `${crossed(account.maximo)}: use outra conta ou um agente gratuito.`
    : `${crossed(account.desenvolver)}: só planejamento, conversa e trabalho urgente.`);
}

// O topo da tela: quanto usou, até quanto pode ir hoje e quando renova.
function limitCard(account) {
  const current = isCurrent(account), goal = account.meta || {}, down = countsDown(account);
  const today = goal.primeiro ? "usar primeiro" : goal.limite === undefined ? "sem leitura para calcular"
    : `${down ? "restar" : "até"} ${percent(shown(account, Math.round(goal.limite)))}`;
  return h("section", { class: "limite-conta" }, h("h3", {}, account.nome),
    h("div", { class: "limite-numeros" },
      h("p", {}, h("strong", {}, current ? percent(shown(account, account.usado)) : "—"), h("span", {}, down ? "restante na semana" : "usado na semana")),
      h("p", { class: "limite-hoje" }, h("strong", {}, today), h("span", {}, goal.limite_final ? `hoje de manhã; depois, ${down ? "restar" : "até"} ${percent(shown(account, goal.limite_final))}` : "hoje"))),
    h("div", { class: "plano-barra " + ((current && account.aviso) || ""), "aria-hidden": "true" },
      current ? h("i", { style: `width:${Math.min(100, shown(account, account.usado))}%` }) : null,
      goal.limite === undefined ? null : h("b", { style: `left:${shown(account, goal.limite)}%`, title: "Meta de hoje" })),
    h("p", {}, account.renova && Date.parse(account.renova) > Date.now() ? renewalText(account.renova, account.sem_hora) : account.lido ? "Já renovou; sem leitura nova" : "Sem leitura"),
    account.lido && current ? h("p", {}, readAt(account)) : null,
    usageWindow(account, "5 horas", account.curta, false));
}

// O próximo card de cada plano, por prioridade. É recomendação: sem dia marcado.
function pickNow(items) {
  const link = (card) => h("button", { class: "link", type: "button", onclick: () => openTask(card.id) }, (card.numero ? `@${card.numero} ` : "") + card.titulo);
  return h("section", { class: "pegar-agora" }, h("h2", {}, "Pegar agora"),
    items.length ? h("ul", {}, items.map((item) => h("li", {}, h("span", { class: "selo neutro" }, item.plano), link(item.card),
      item.card.prioridade ? h("span", { class: "vazio" }, `P${item.card.prioridade}, ${item.card.prioridade_motivo}`) : null,
      item.andamento.length ? h("span", { class: "vazio" }, "em andamento: ", item.andamento.map((card, index) => [index ? ", " : null,
        h("button", { class: "link", type: "button", title: card.titulo, onclick: () => openTask(card.id) }, card.numero ? `@${card.numero}` : card.titulo)])) : null)))
      : h("p", { class: "vazio" }, "Nenhum plano com card pronto para começar."));
}

// Meta do dia por conta: até onde ir, de hoje em diante, ou a última leitura de um dia passado.
function dayUsage(day, today) {
  const past = day.data < today, value = (item) => past ? item.usado : item.limite;
  const known = day.uso.some((item) => (item.primeiro && !past) || value(item) !== undefined);
  return [known || !day.uso.length ? null : h("span", { class: "plano-uso" }, past ? "Sem leitura neste dia" : "Uso sem dados"),
    known ? day.uso.map((item) => {
      const amount = (number) => percent(shown(item, number)), goal = countsDown(item) ? "restar " : "até ";
      return h("span", { class: "plano-uso" }, h("span", {}, item.nome),
        h("b", {}, value(item) === undefined ? (item.primeiro ? "usar primeiro" : "sem dados")
          : past ? amount(item.usado) + (countsDown(item) ? " restante" : " usado") : goal + amount(Math.round(item.limite)) + (item.limite_final ? " de manhã" : ""),
          item.limite_final ? h("span", {}, `${goal}${amount(item.limite_final)}${item.renova ? ` às ${shortHour(item.renova)}` : " no resto do dia"}`) : null));
    }) : null,
    day.uso.filter((item) => item.renova !== undefined).map((item) => h("span", { class: "plano-renova" }, `${item.nome} renova` + (item.renova ? ` às ${shortHour(item.renova)}` : "")))];
}

// Prazos do dia, dos mesmos cards da tela Calendário.
function dueCards(day) {
  return app.estado.tarefas.filter((task) => task.prazo === day.data && !["concluido", "arquivado"].includes(task.papel));
}

function limitDay(day, today) {
  const due = dueCards(day);
  return h("article", { class: "dia-card plano-card" + (day.data === today ? " hoje" : ""), "aria-label": `${longDay(day.data)}, ${fmtDate(day.data)}` },
    h("div", { class: "dia-topo" }, h("span", {}, weekday(day.data)), h("strong", {}, day.data.slice(8, 10))),
    day.lembretes.map((item) => h("p", { class: "plano-lembrete" }, item.hora ? h("b", {}, shortHour(item.hora) + " ") : null, item.texto)),
    due.map((task) => h("button", { class: "link plano-prazo", type: "button", onclick: () => openTask(task.id) }, "Prazo: " + (task.numero ? `@${task.numero} ` : "") + task.titulo)),
    h("div", { class: "plano-usos" }, dayUsage(day, today)));
}

function weekLimits(plan, ref) {
  const done = plan.concluidos;
  app.planoContas = plan.contas;  // o painel de contas volta a esta lista se uma alteração falhar
  return [h("div", { class: "limites-topo" }, plan.contas.map(limitCard)),
    plan.contas.map(accountWarning),
    pickNow(plan.pegar),
    dayNav("plano", ref, 7, `${fmtDate(plan.inicio)} a ${fmtDate(plan.dias[plan.dias.length - 1].data)}`),
    h("div", { class: "plano-linha", style: `--dias:${plan.dias.length}` }, plan.dias.map((day) => limitDay(day, plan.hoje))),
    done && h("p", { class: "plano-marcas" }, `Concluídos nos últimos ${done.dias} dias: ${done.do_plano} do plano e ${done.fora_do_plano} fora do plano. As metas são uma referência e nada trava.`),
    accountsPanel(plan.contas)];
}

// Aba Rotinas (#926): hoje, semana e o que ainda não funciona. Só mostra e registra; nada é agendado aqui.
const ROUTINE_DAYS = { seg: "segunda", ter: "terça", qua: "quarta", qui: "quinta", sex: "sexta", sab: "sábado", dom: "domingo" };
const ROUTINE_STATES = { vai: ["→", "Vai rodar"], agora: ["→", "No horário"], rodou: ["✓", "Rodou"], falhou: ["✕", "Falhou"], sem_registro: ["!", "Sem registro"] };

function routineRule(item) {
  const rule = item.quando;
  if (!rule) return "Horário a definir";
  if (rule === "entregas") return "Por quantidade de entregas";
  if (rule === "sem-dia") return "Sem dia fixo";
  const [days, time] = rule.split(" ");
  const names = days === "todo-dia" ? "Todo dia" : days === "seg,ter,qua,qui,sex" ? "Segunda a sexta"
    : days.split(",").map((day) => ROUTINE_DAYS[day]).join(", ").replace(/^./, (letter) => letter.toUpperCase());
  if (!time) return names;
  const [from, to] = time.split("-");
  return `${names}, ${to ? `das ${shortHour(from)} às ${shortHour(to)}` : `às ${shortHour(from)}`}`;
}

function routineTag(item) {
  const days = item.quando.split(" ")[0];
  const [kind, name] = !days ? ["definir", "horário a definir"] : days === "entregas" ? ["entregas", "por entregas"] : days === "sem-dia" ? ["so", "só neste dia"]
    : days === "todo-dia" || days === "seg,ter,qua,qui,sex" ? ["diaria", "diária"] : ["semanal", "semanal"];
  return h("span", { class: "selo neutro rotina-tipo", "data-tipo": kind }, name);
}

function routineState(state) {
  const [mark, name] = ROUTINE_STATES[state];
  return h("span", { class: "rotina-estado", "data-estado": state }, h("b", { "aria-hidden": "true" }, mark), name);
}

function routineMoment(value) {
  const [date, time] = value.split(" ");
  const distance = daysUntil(date);
  const day = { "-1": "ontem", 0: "hoje", 1: "amanhã" }[distance] || `${longDay(date)}, ${fmtDate(date)}`;
  return day + (time && time !== "00:00" ? ", às " + shortHour(time) : "");
}

function routineCounter(item) {
  if (!item.contador) return "Ainda sem revisão gravada para contar";
  const { entregas, dias, minimo_entregas: deliveries, minimo_dias: days, pronta } = item.contador;
  const count = `${entregas} de ${deliveries} entregas`;
  if (pronta) return `${count}. Pronta para rodar`;
  const missing = [entregas < deliveries ? `${deliveries - entregas} entrega(s)` : "", dias < days ? `${days - dias} dia(s)` : ""].filter(Boolean);
  return `${count}. Falta: ${missing.join(" e ")}`;
}

function routineNext(item) {
  if (item.situacao === "encerrada") return "Encerrada";
  if (item.situacao !== "ativa") return item.situacao === "proposta" ? "Depois de aprovada" : "Depois de ligada";
  if (item.quando === "entregas") return routineCounter(item);
  return item.proxima ? routineMoment(item.proxima) : "Sem data marcada";
}

function routineName(item) {
  return h("button", { class: "link rotina-nome", type: "button", "data-focus": "rotina-" + item.id, title: "Ver o histórico", onclick: () => openRoutine(item) }, item.nome);
}

function routineCards(run) {
  return run.tarefas.length ? h("span", { class: "rotina-cards" }, "Cards: ", run.tarefas.map((task, index) => [index ? ", " : null,
    h("button", { class: "link", type: "button", title: task.titulo, onclick: () => { closePreview(); openTask(task.id); } }, task.numero ? `@${task.numero}` : task.titulo)])) : null;
}

function routineDocument(run) {
  if (run.confidencial) {
    if (!run.disponivel) return h("span", { class: "vazio" }, run.nesta_maquina ? "Original confidencial não encontrado nesta máquina" : `Original confidencial em outra máquina: ${run.maquina}`);
    return h("button", { class: "link", type: "button", onclick: () => openRoutineOriginal(run) }, "Abrir o original, só nesta máquina");
  }
  const url = taskLinkUrl(run.documento);
  return url ? h("a", { href: url.href, target: "_blank", rel: "noopener noreferrer" }, "Abrir o documento") : null;
}

async function openRoutineOriginal(run) {
  try {
    const response = await fetch("/api/rotinas/documento?vez=" + encodeURIComponent(run.id), { headers: { "X-YABook-Token": TOKEN } });
    if (!response.ok) throw new Error((await response.json()).error);
    const name = decodeURIComponent((response.headers.get("Content-Disposition") || "").split("UTF-8''")[1] || "documento");
    const blob = await response.blob();
    openPreview([{ nome: name, tamanho: blob.size, nota: "só nesta máquina", load: async () => blob }], 0);
  } catch (error) { announce("Não foi possível abrir o documento: " + error.message); }
}

async function decideRoutine(run, button, answer) {
  button.disabled = true;
  try {
    const response = await sendWrite("/api/rotinas", { method: "POST",
      headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN }, body: JSON.stringify({ vez: run.id, resposta: answer }) });
    if (!response.ok) throw new Error((await response.json()).error || response.statusText);
    announce({ aceito: "Marcada: pode seguir", descartado: "Marcada: não", depois: "Deixada para depois" }[answer] || "Marcada como decidida");
    render();
  } catch (error) { button.disabled = false; announce("Não foi possível marcar: " + error.message); }
}

// Histórico, cards que nasceram e quantas vezes a rotina deu em alguma coisa.
function openRoutine(item) {
  closePreview();
  const close = h("button", { type: "button", class: "botao pequeno", "aria-label": "Fechar", title: "Fechar (Esc)" }, icon("fechar"));
  const dialog = h("dialog", { class: "rotina-detalhe", "aria-label": "Rotina: " + item.nome },
    h("header", {}, h("h2", {}, item.nome), close),
    h("p", { class: "vazio" }, [routineRule(item), item.onde, item.quem_nome].filter(Boolean).join(" · ")),
    item.nota ? h("p", {}, item.nota) : null,
    h("p", {}, h("strong", {}, "Próxima: "), routineNext(item)),
    item.atrasada ? h("p", { class: "rotina-atraso" }, "Atrasada: sem registro desde " + routineMoment(item.atrasada)) : null,
    h("p", {}, `${item.vezes} ${item.vezes === 1 ? "vez registrada" : "vezes registradas"}; ${item.geraram} ${item.geraram === 1 ? "gerou" : "geraram"} tarefa ou decisão.`),
    h("h3", {}, "Histórico"),
    item.historico.length ? h("ul", {}, item.historico.map((run) => h("li", {},
      h("div", { class: "rotina-vez" }, h("strong", {}, routineMoment(run.data)), routineState(run.situacao)),
      h("span", {}, run.resultado),
      run.pendente ? h("span", {}, "Ficou pendente: " + run.pendente) : null,
      run.decisao ? h("span", {}, (run.decidida ? "Decidido: " : "Para decidir: ") + run.decisao + (run.resposta ? ` (${run.resposta})` : "")) : null,
      routineCards(run), routineDocument(run))))
      : h("p", { class: "vazio" }, "Nenhuma vez registrada."));
  const state = { dialog };
  app.visualizador = state;
  close.addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => { dialog.remove(); if (app.visualizador === state) app.visualizador = null; });
  document.body.append(dialog);
  dialog.showModal();
}

function routineToday(entry, item) {
  const run = entry.vez;
  return h("li", { "data-estado": entry.estado }, h("span", { class: "rotina-hora" }, entry.hora ? shortHour(entry.hora) : "—"),
    h("div", {}, routineName(item),
      run ? [h("span", { class: "rotina-trouxe" }, run.resultado), run.pendente ? h("span", { class: "vazio" }, "Ficou pendente: " + run.pendente) : null, routineCards(run), routineDocument(run)]
        : item.nota ? h("span", { class: "vazio" }, item.nota) : null),
    routineTag(item), routineState(entry.estado));
}

function routineGroup(title, rows, hint) {
  return h("section", {}, h("h3", {}, `${title} (${rows.length})`), h("p", { class: "vazio" }, hint),
    rows.length ? h("ul", {}, rows.map((item) => h("li", {}, routineName(item), routineTag(item),
      h("span", { class: "vazio" }, [routineRule(item), item.nota].filter(Boolean).join(". "))))) : null);
}

function routineDecisions(title, entries, byId) {
  return entries.length ? h("section", { class: "rotinas-decidir" }, h("h2", {}, `${title} (${entries.length})`),
    h("ul", {}, entries.map(({ rotina, vez }) => h("li", {}, h("div", {}, h("strong", {}, vez.decisao),
      h("span", { class: "vazio" }, routineName(byId[rotina]), " · ", routineMoment(vez.data)), routineCards(vez), routineDocument(vez),
      vez.item ? h("span", {}, "Recomendação: " + vez.item.recomendacao) : null),
      vez.item ? [["Pode seguir", "aceito"], ["Não", "descartado"], ["Depois", "depois"]].map(([label, answer]) =>
        h("button", { class: "botao", type: "button", "data-focus": answer + "-" + vez.id, "aria-label": label + ": " + vez.decisao,
          onclick: (event) => decideRoutine(vez, event.currentTarget, answer) }, label))
      : h("button", { class: "botao", type: "button", "data-focus": "decidir-" + vez.id, "aria-label": "Já decidi: " + vez.decisao,
        onclick: (event) => decideRoutine(vez, event.currentTarget) }, "Já decidi"))))) : null;
}

function weekRoutines(data, ref) {
  if (!data.rotinas.length) return emptyState("Nenhuma rotina ainda", "Peça ao agente para criar uma rotina, dizendo o nome e quando ela acontece.");
  const byId = Object.fromEntries(data.rotinas.map((item) => [item.id, item]));
  const active = data.rotinas.filter((item) => item.situacao === "ativa");
  const next = active.filter((item) => item.proxima).sort((a, b) => a.proxima.localeCompare(b.proxima))[0];
  const late = active.filter((item) => item.atrasada), counted = active.filter((item) => item.quando === "entregas");
  const undated = active.filter((item) => !item.quando || (item.quando === "sem-dia" && !item.proxima));
  return [
    routineDecisions("Precisa de você", data.decisoes, byId),
    routineDecisions("Para depois", data.para_depois || [], byId),
    h("section", {}, h("h2", {}, `Hoje, ${longDay(data.hoje)}, ${fmtDate(data.hoje)}`),
      data.itens_hoje.length ? h("ul", { class: "rotinas-hoje" }, data.itens_hoje.map((entry) => routineToday(entry, byId[entry.rotina])))
        : h("p", { class: "rotinas-nada" }, "Nenhuma rotina roda hoje.", next ? h("span", { class: "vazio" }, `Próxima: ${next.nome}, ${routineMoment(next.proxima)}.`) : null),
      late.length ? h("p", { class: "rotina-atraso" }, "Atrasadas, sem registro: ", late.map((item, index) => [index ? "; " : null, routineName(item), ` desde ${routineMoment(item.atrasada)}`])) : null),
    h("section", {}, h("h2", {}, "Semana"), dayNav("rotinas", ref, 7, `${fmtDate(data.dias[0].data)} a ${fmtDate(data.dias[6].data)}`),
      h("div", { class: "plano-linha rotinas-semana", style: "--dias:7" }, data.dias.map((day) =>
        h("article", { class: "dia-card" + (day.data === data.hoje ? " hoje" : ""), "aria-label": `${longDay(day.data)}, ${fmtDate(day.data)}` },
          h("div", { class: "dia-topo" }, h("span", {}, weekday(day.data)), h("strong", {}, day.data.slice(8, 10))),
          day.itens.length ? h("ul", {}, day.itens.map((entry) => h("li", {}, entry.hora ? h("span", { class: "rotina-hora" }, shortHour(entry.hora)) : null,
            routineName(byId[entry.rotina]), routineTag(byId[entry.rotina]), routineState(entry.estado)))) : h("p", { class: "vazio" }, "Nada roda")))),
      counted.map((item) => h("p", { class: "rotinas-nada" }, h("span", {}, routineName(item), " ", routineTag(item)), h("span", { class: "vazio" }, "Sem dia: " + routineCounter(item)))),
      undated.map((item) => h("p", { class: "rotinas-nada" }, routineName(item), h("span", { class: "vazio" }, item.quando ? "Sem dia fixo e sem data marcada" : "Horário a definir")))),
    h("section", {}, h("h2", {}, "Ainda não funcionam"), h("div", { class: "rotinas-faltam" },
      routineGroup("Falta ligar", data.rotinas.filter((item) => item.situacao === "desligada"), "Já existem, mas não rodam sozinhas."),
      routineGroup("Só proposta", data.rotinas.filter((item) => item.situacao === "proposta"), "Ainda são ideia ou desenho.")))];
}

function shiftDate(iso, days) {
  const date = new Date(iso + "T12:00:00");
  date.setDate(date.getDate() + days);
  return date.toISOString().slice(0, 10);
}

function dayNav(view, current, step, title) {
  const go = (value) => { app[view] = value; render(); };
  return h("div", { class: "filtros" },
    h("button", { class: "botao", type: "button", "data-focus": "data-anterior", "aria-label": step === 7 ? "Semana anterior" : "Dia anterior", disabled: !!SNAPSHOT, onclick: () => go(shiftDate(current, -step)) }, "←"),
    h("strong", {}, title),
    h("button", { class: "botao", type: "button", "data-focus": "data-proxima", "aria-label": step === 7 ? "Próxima semana" : "Próximo dia", disabled: !!SNAPSHOT, onclick: () => go(shiftDate(current, step)) }, "→"),
    h("button", { class: "botao", type: "button", "data-focus": "data-hoje", disabled: !!SNAPSHOT, onclick: () => go(app.estado.hoje) }, "Hoje"));
}

function when(ts) {
  if (!ts) return "";
  // Horário com fuso (UTC ou outro) é mostrado no de São Paulo; sem fuso já é o local.
  if (/T.*(Z|[+-]\d{2}:?\d{2})$/.test(ts)) ts = new Date(ts).toLocaleString("sv-SE", { timeZone: "America/Sao_Paulo" }).replace(" ", "T");
  const [date, time] = ts.split("T");
  return `${fmtDate(date)} ${time.slice(0, 5)}`;
}

const FIELD_LABELS = { documentos: "documentos", documentos_gerais: "documento geral", anexos: "anexos", proximo_passo: "próximo passo", descricao: "descrição", coluna: "coluna", prazo: "prazo", titulo: "título",
  aguardando: "aguardando", aguardando_desde: "aguardando desde", ficha: "texto da ficha", prioridade: "prioridade", assunto: "assunto", assuntos_secundarios: "assuntos secundários", tipo_trabalho: "tipo de trabalho", size: "size", pai: "faz parte de",
  nivel: "nível", issue: "issue", demanda: "demanda", projeto: "projeto", pessoal: "pessoal", ordem: "ordem", resposta: "resposta" };

function eventDetail(e, titles) {
  if (e.acao === "arquivar") return e.motivo || "";
  if (e.acao === "analise") return `${(e.eventos || []).length} ação(ões): ${e.resultado || ""}`;
  if (e.de && e.para) return `${columnName(e.de)} → ${columnName(e.para)}`;
  if (e.campos) return "Campos alterados: " + e.campos.map((c) => FIELD_LABELS[c] || c).join(", ");
  if (e.acao === "capturar") return `${(e.criadas || []).length} criada(s), ${(e.atualizadas || []).length} atualizada(s)`;
  if (e.horas) return hours(e.horas);
  return e.resultado || e.coluna || "";
}

async function copy(text, button) {
  try {
    await navigator.clipboard.writeText(text);
    const old = [...button.childNodes];
    fill(button, icon("check"), "Copiado");
    setTimeout(() => { fill(button, old); }, 1500);
  } catch (error) {
    window.prompt("Copie o texto:", text);
  }
}

function currentView() {
  const name = location.hash.replace("#", "").split("/")[0];  // Documentos leva a página no endereço
  return VIEWS[name] ? name : ORDER[0];
}

function decisionsLabel(count) {
  return count === 1 ? "1 decisão espera por você" : count ? `${count} decisões esperam por você` : "";
}

function renderTitle() {
  document.title = VIEWS[currentView()].titulo + " · YABook Tasks";
}

function renderViewHeader(name) {
  if (app.headerView !== name) {
    document.getElementById("visao-titulo").textContent = VIEWS[name].titulo;
    fill(document.getElementById("visao-icone"), icon(VIEWS[name].icone));
    renderTitle();
    app.headerView = name;
  }
  const date = document.getElementById("hoje-data");
  if (app.estado && date.dateTime !== app.estado.hoje) {
    date.dateTime = app.estado.hoje;
    fill(date, icon("calendario"), new Date(app.estado.hoje + "T12:00:00").toLocaleDateString("pt-BR", { day: "numeric", month: "short", timeZone: "America/Sao_Paulo" }));
  }
}

function buildMenu(nav) {
  const button = (name) => h("button", {
    type: "button", class: "nav-item", "data-view": name,
    onclick: () => { setMenuOpen(false); location.hash = name; document.getElementById("conteudo").focus({ preventScroll: true }); },
    onkeydown: (event) => {
      const visible = menuOrder().filter((item) => !app.menu.buttons[item].hidden), index = visible.indexOf(name);
      let target;
      if (event.key === "ArrowRight" || event.key === "ArrowDown") target = (index + 1) % visible.length;
      else if (event.key === "ArrowLeft" || event.key === "ArrowUp") target = (index - 1 + visible.length) % visible.length;
      else if (event.key === "Home") target = 0;
      else if (event.key === "End") target = visible.length - 1;
      else return;
      event.preventDefault();
      app.menu.buttons[visible[target]].focus();
      location.hash = visible[target];
    },
  }, icon(VIEWS[name].icone), h("span", { class: "nav-texto" }, VIEWS[name].titulo), h("span", { class: "contador", "data-count": name }));
  const sum = h("span", { class: "contador" });
  const menu = app.menu = {
    buttons: Object.fromEntries(ORDER.map((name) => [name, button(name)])), sum,
    toggle: h("button", { type: "button", class: "nav-mais", title: "Mais telas", onclick: () => { app.maisTelas = !app.maisTelas; renderTabs(); } },
      icon("mais"), h("span", { class: "nav-texto" }, "Mais telas"), sum, h("i", { "aria-hidden": "true" })),
    // No celular o menu fecha e esconde este botão: o foco passa ao botão Menu, para onde o painel devolve ao fechar.
    organize: h("button", { type: "button", class: "nav-organizar", title: "Organizar menu", onclick: () => { setMenuOpen(false, true); showMenuOrganizer(); } },
      icon("editar"), h("span", { class: "nav-texto" }, "Organizar menu")),
    pinned: h("div", { class: "nav-grupo", role: "group", "aria-label": "Telas fixas" }),
    more: h("div", { class: "nav-grupo", role: "group", "aria-label": "Mais telas" }),
  };
  fill(nav, menu.pinned, menu.more);
}

function renderTabs() {
  const nav = document.getElementById("abas");
  const current = currentView();
  const counts = { perguntas: decisionsWaiting(), prazos: app.estado?.prazos.length, historico: app.estado?.eventos_pendentes };
  if (!app.menu) buildMenu(nav);
  const { buttons, toggle, organize, sum } = app.menu;
  const pinned = pinnedViews(), order = menuOrder(), open = !!app.maisTelas;
  if (!order.includes(current)) order.push(current);  // aberta pelo endereço: continua no menu, para o teclado ter onde parar
  const arranged = [pinned.length, ...order].join();
  if (app.menu.order !== arranged) {
    for (const name of ORDER) if (!order.includes(name)) buttons[name].hidden = true;
    // Move os mesmos botões, sem recriar: o foco volta para "Organizar menu" ao fechar o painel.
    app.menu.pinned.append(...pinned.map((name) => buttons[name]));
    app.menu.more.append(toggle, ...order.slice(pinned.length).map((name) => buttons[name]), organize);
    app.menu.order = arranged;
  }
  app.menu.pinned.hidden = !pinned.length;
  toggle.setAttribute("aria-expanded", String(open));
  organize.hidden = !open;
  let hidden = 0;
  order.forEach((name, index) => {
    const button = buttons[name], count = button.querySelector(".contador"), shortcut = viewShortcut(index);
    button.title = VIEWS[name].titulo + (shortcut ? ` (${shortcut})` : "");
    if (shortcut) button.setAttribute("aria-keyshortcuts", shortcut);
    else button.removeAttribute("aria-keyshortcuts");
    if (name === current) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
    button.tabIndex = name === current ? 0 : -1;
    count.textContent = counts[name] || "";
    count.hidden = !counts[name];
    // Com o grupo fechado, a tela recolhida que está aberta continua à vista, com o próprio aviso.
    // Decisões com algo pendente nunca se recolhe: o número aparece em qualquer tela.
    button.hidden = !open && index >= pinned.length && name !== current && !(name === "perguntas" && counts.perguntas);
    if (button.hidden) hidden += counts[name] || 0;
  });
  renderTitle();
  const waiting = document.getElementById("menu-decisoes");
  if (waiting) { waiting.textContent = counts.perguntas || ""; waiting.title = decisionsLabel(counts.perguntas); }
  sum.textContent = hidden || "";
  sum.hidden = !hidden;
  sum.title = hidden ? "Avisos das telas recolhidas" : "";
  if (app.tabsView !== current) {
    buttons[current].scrollIntoView({ block: "nearest", inline: "nearest" });
    app.tabsView = current;
  }
}

// Fixar, soltar e reordenar por botões: vale igual no teclado e no celular.
function showMenuOrganizer() {
  const list = h("div", { class: "menu-organizar" });
  const save = (names, focus) => {
    setPref("menu.fixas", JSON.stringify(names));
    renderTabs();
    draw();
    const target = [...list.querySelectorAll("button")].filter((button) => !button.disabled && button.dataset.focus?.startsWith(focus + ":"));
    (target.find((button) => button.dataset.focus === app.menuFoco) || target[0])?.focus();
  };
  const action = (name, key, text, names, disabled = false) => h("button", { type: "button", class: "botao pequeno", disabled,
    "data-focus": `${name}:${key}`, "aria-label": `${text}: ${VIEWS[name].titulo}`,
    onclick: () => { app.menuFoco = `${name}:${key}`; save(names, name); } }, text);
  const swap = (names, from, to) => names.map((name, index) => index === from ? names[to] : index === to ? names[from] : name);
  const row = (name, ...actions) => h("li", {}, icon(VIEWS[name].icone), h("span", {}, VIEWS[name].titulo), actions);
  const draw = () => {
    const pinned = pinnedViews(), others = menuOrder().slice(pinned.length);
    fill(list,
      h("h3", {}, "Fixas"),
      pinned.length ? h("ul", {}, pinned.map((name, index) => row(name,
        action(name, "subir", "Subir", swap(pinned, index, index - 1), index === 0),
        action(name, "descer", "Descer", swap(pinned, index, index + 1), index === pinned.length - 1),
        action(name, "fixar", "Soltar", pinned.filter((item) => item !== name))))) : h("p", { class: "vazio" }, "Nenhuma tela fixa."),
      h("h3", {}, "Mais telas"),
      others.length ? h("ul", {}, others.map((name) => row(name, action(name, "fixar", "Fixar", [...pinned, name])))) : h("p", { class: "vazio" }, "Todas as telas estão fixas."),
      h("button", { type: "button", class: "botao pequeno", onclick: () => save(DEFAULT_PINNED, DEFAULT_PINNED[0]) }, "Voltar ao menu inicial"));
  };
  draw();
  if (!leaveCard()) return;
  showPanel(h("h2", {}, "Organizar menu"), h("p", { class: "vazio" }, "A escolha vale só neste computador. As teclas Alt+número seguem a ordem do menu."), list);
}

function announce(message) {
  const feedback = document.getElementById("feedback");
  if (!feedback) return;
  clearTimeout(app.feedbackTimer);
  feedback.textContent = message;
  app.feedbackTimer = setTimeout(() => { feedback.textContent = ""; }, 3500);
}

function emptyState(title, description, action) {
  return h("div", { class: "estado-vazio" }, icon("quadro"), h("h3", {}, title),
    description ? h("p", {}, description) : null, action || null);
}

function loadingState() {
  return h("div", { class: "carregando", role: "status" }, h("p", { class: "vazio" }, "Carregando…"),
    h("div", { class: "esqueleto-pilha", "aria-hidden": "true" }, Array.from({ length: 3 }, () => h("div", { class: "esqueleto" }))));
}

const CONTROLS = "button, input, select, a, .card, .card-issue-linha";

function rememberControl() {
  const focused = document.activeElement;
  for (const group of ["opcoes", "edicao", "conteudo"]) {
    const container = document.getElementById(group);
    if (!container.contains(focused)) continue;
    const controls = [...container.querySelectorAll(CONTROLS)];
    return { node: focused, group, key: focused.dataset.focus || focused.dataset.id, id: focused.id, index: controls.indexOf(focused),
      cursor: focused.type === "text" ? [focused.selectionStart, focused.selectionEnd] : null };
  }
  return null;
}

function restoreControl(saved) {
  if (!saved || saved.node.isConnected || document.activeElement !== document.body) return;
  const container = document.getElementById(saved.group);
  const controls = [...container.querySelectorAll(CONTROLS)];
  const target = controls.find((node) => (saved.id && node.id === saved.id) || (saved.key && (node.dataset.focus || node.dataset.id) === saved.key)) || controls[saved.index];
  if (!target || target.disabled) return;
  target.focus({ preventScroll: true });
  if (saved.cursor && target.type === "text") target.setSelectionRange(...saved.cursor);
}

function prepareTables(node, name) {
  const tables = [...(node.tagName === "TABLE" ? [node] : []), ...node.querySelectorAll("table")];
  for (const table of tables) {
    if (table.parentElement?.classList.contains("tabela-rolagem")) continue;
    const title = "Tabela de " + VIEWS[name].titulo;
    table.setAttribute("aria-label", title);
    const wrapper = h("div", { class: "tabela-rolagem", tabindex: "0", role: "region", "aria-label": title });
    if (table === node) { wrapper.append(table); node = wrapper; }
    else { table.replaceWith(wrapper); wrapper.append(table); }
  }
  return node;
}

// Detalhes abertos pela pessoa, pelo título e pelo item da lista ou linha da tabela. Os números do título mudam com os dados.
function detailKey(node) {
  return node.getAttribute?.("data-plano") || [node.querySelector("summary")?.textContent.replace(/\d+/g, ""), (node.closest("li") || node.closest("tr")?.cells[0])?.textContent].join("|");
}

// `updating`: os dados mudaram com a pessoa na tela; o que ela lê ou abriu continua no lugar.
async function render(updating) {
  if (app.draggingTrack) { app.renderHeld = true; return; }  // trocar o Quadro agora soltaria o trilho da mão
  // Tela com dados próprios desenha sem esperar o estado do quadro; o que depende dele entra depois.
  if (!app.estado && !(VIEWS[currentView()].semEstado && !SNAPSHOT)) return;
  const request = app.renderRequest = (app.renderRequest || 0) + 1;
  const savedFocus = rememberControl();
  renderTabs();
  const name = currentView();
  renderViewHeader(name);
  const main = document.getElementById("conteudo");
  main.dataset.view = name;
  const changedView = app.view !== name;
  const oldBoard = !changedView && main.querySelector(".quadro");
  const scroll = oldBoard ? { x: oldBoard.scrollLeft, mainX: main.scrollLeft, mainY: main.scrollTop,
    // Coluna vazia recolhida não tem área de itens: guarda só as que rolam.
    columns: [...oldBoard.querySelectorAll(".coluna")].map((n) => [n.dataset.coluna, n.querySelector(".itens")?.scrollTop || 0]) } : null;
  const opened = new Set(changedView ? [] : [...main.querySelectorAll("details[open]")].map(detailKey));
  // Outra aba ou página da mesma tela é conteúdo novo: não pode ficar parada no anterior esperando o servidor.
  const part = [name, VIEWS[name].parte?.()].filter(Boolean).join(" ");
  const quiet = !changedView && app.viewPronta === part;  // o que já está desenhado não volta para "Carregando"
  app.view = name;
  screenReads = new Set();
  warnStale();
  document.documentElement.dataset.visao = name;
  if (changedView) renderNavigation();
  if (changedView && app.decisoesGrupo === "outros") app.decisoesGrupo = null;  // "Outros chats" abre sempre fechada
  if (changedView && app.docs) Object.assign(app.docs, { rota: null, endereco: null, aberta: null });  // vir de outra tela é entrada nova
  main.classList.toggle("quadro-ativo", name === "quadro");
  main.setAttribute("aria-busy", "true");
  const filter = document.querySelector(".filtro");
  filter.hidden = name === "semana" || name === "ficha" || name === "metricas" || name === "testes" || name === "fila" || name === "mapa" || name === "equipe";
  document.getElementById("filtro").setAttribute("aria-label", name === "historico" ? "Filtrar histórico" : name === "materiais" ? "Filtrar materiais" : name === "documentos" ? "Buscar documentos por título ou texto" : "Filtrar tarefas");
  document.getElementById("filtro").placeholder = name === "historico" ? "Buscar nas ações carregadas…" : name === "documentos" ? "Buscar por título ou texto…" : `Buscar em ${VIEWS[name].titulo.toLocaleLowerCase("pt-BR")}…`;
  const estado = app.estado ? effectiveState() : null;
  const options = VIEWS[name].opcoes ? VIEWS[name].opcoes(estado) : [];
  fill(document.getElementById("opcoes"), options);
  // A busca continua visível com os filtros e a ordenação recolhidos.
  const toggle = document.getElementById("alternar-filtros");
  if (toggle) {
    toggle.hidden = !options.length;
    const active = document.querySelectorAll("#opcoes .filtro-ativo").length;
    toggle.classList.toggle("filtro-ativo", active > 0);
    toggle.querySelector(".filtros-contagem")?.remove();
    if (active) toggle.append(h("span", { class: "filtros-contagem", title: `${active} filtro${active > 1 ? "s" : ""} ativo${active > 1 ? "s" : ""}` }, String(active)));
    toggle.onclick = () => setFiltersOpen(!document.querySelector(".barra-filtro").classList.contains("filtros-abertos"));
    closeFiltersOnOutside();
  }
  const clear = document.getElementById("limpar-filtros");
  if (clear) {
    clear.hidden = !VIEWS[name].limpar;
    clear.onclick = () => VIEWS[name].limpar?.();
  }
  const context = document.getElementById("contexto"), saved = document.getElementById("filtros-salvos");
  if (context) {
    context.hidden = !["quadro", "metricas", "materiais"].includes(name) || (name === "materiais" && !!SNAPSHOT);
    fill(context, name === "quadro" ? boardContextControl() : name === "metricas" ? analysisTabsControl() : name === "materiais" && !SNAPSHOT ? materialTabsControl(estado) : []);
  }
  const activeRow = document.getElementById("filtros-ativos");
  if (activeRow) {
    const chips = name === "quadro" ? activeFilterChips(estado) : [];
    activeRow.hidden = !chips.length;
    fill(activeRow, chips);
  }
  if (saved) {
    const chips = name === "quadro" ? savedFilterChips() : [];
    saved.hidden = !chips.length;
    fill(saved, chips);
  }
  fillPlans(estado, name === "quadro");
  app.contagem = null;
  let loading;
  try {
    renderToolbar();
    restoreControl(savedFocus);
    const result = VIEWS[name].render(estado);
    const asynchronous = result && typeof result.then === "function";
    if (asynchronous && !quiet) loading = setTimeout(() => {
      if (request !== app.renderRequest) return;
      app.viewPronta = null;
      boardEdgeHandle?.disconnect();  // a tela anterior sai agora, não quando a resposta chegar
      boardEdgeHandle = null;
      main.replaceChildren(VIEWS[name].esperando?.() || loadingState());
      restoreControl(savedFocus);
    }, changedView ? 120 : 30);  // o que já foi lido aparece antes disso, sem piscar
    let node = asynchronous ? await result : result;
    if (request !== app.renderRequest) return;
    clearTimeout(loading);
    node = prepareTables(node, name);
    boardEdgeHandle?.disconnect();
    boardEdgeHandle = null;
    document.getElementById("menu-codigo-tarefa")?.remove();
    if (main.childNodes.length !== 1 || main.firstChild !== node) {  // mesmo nó: preserva foco e seleção
      if (opened.size) for (const details of node.querySelectorAll("details:not(.agt-outros)")) if (opened.has(detailKey(details))) details.open = true;
      fill(main, node);
    }
    app.viewPronta = part;
    const next = !SNAPSHOT && VIEWS[name].adiante?.(estado);
    if (next) setTimeout(() => readAhead(name, next), 50);  // depois de a aba atual aparecer
    const board = main.querySelector(".quadro");
    if (board) boardEdgeHandle = boardEdge(board);  // antes da rolagem: o trilho muda a altura das colunas
    if (scroll) {
      if (board) {
        board.scrollLeft = scroll.x;
        for (const column of board.querySelectorAll(".coluna")) {
          const saved = scroll.columns.find(([id]) => id === column.dataset.coluna);
          const list = column.querySelector(".itens");
          if (saved && list) list.scrollTop = saved[1];
        }
      }
      main.scrollLeft = scroll.mainX; main.scrollTop = scroll.mainY;
    } else if (changedView) { main.scrollTop = 0; main.scrollLeft = 0; }
    if (changedView) {
      main.classList.remove("entrando");
      requestAnimationFrame(() => { if (request === app.renderRequest) main.classList.add("entrando"); });
      document.getElementById("anuncio").textContent = "Visão " + VIEWS[name].titulo;
    }
  } catch (error) {
    if (request !== app.renderRequest) return;
    main.replaceChildren(h("div", { class: "aviso erro", role: "alert" }, h("p", {}, "Não foi possível carregar esta visão: " + error.message),
      h("button", { class: "botao", type: "button", onclick: render }, "Tentar novamente")));
  } finally {
    clearTimeout(loading);
    if (request === app.renderRequest) main.setAttribute("aria-busy", "false");
  }
  if (request !== app.renderRequest) return;
  warnStale();
  restoreControl(savedFocus);
  document.getElementById("contagem").textContent = app.contagem === null || app.contagem === undefined ? "" : String(app.contagem);
}

const THEMES = [["auto", "Tema: automático", "auto"], ["light", "Tema: claro", "sol"], ["dark", "Tema: escuro", "lua"]];

function setMenuOpen(open, restoreFocus = false) {
  const button = document.getElementById("menu-visoes");
  app.menuOpen = open;
  document.querySelector(".navegacao").classList.toggle("menu-aberto", open);
  button.setAttribute("aria-expanded", String(open));
  button.setAttribute("aria-label", open ? "Fechar menu de navegação" : "Abrir menu de navegação");
  fill(button, icon(open ? "fechar" : "painel"), h("span", {}, "Menu"), h("span", { class: "contador", id: "menu-decisoes" }, (app.estado && decisionsWaiting()) || ""));
  if (open) document.querySelector('#abas [aria-current="page"]')?.focus({ preventScroll: true });
  if (restoreFocus) button.focus();
}

function renderNavigation() {
  let saved = app.navPreference;
  try { saved = localStorage.getItem("yabook.navegacao") || saved; } catch (error) { /* preferência só nesta página */ }
  // Conversas usa a largura toda: ali a navegação começa compacta, sem mudar a preferência das outras visões.
  const compact = currentView() === "conversas" ? !app.navConversas : saved ? saved === "compacta" : matchMedia("(max-width: 1190px)").matches;
  document.documentElement.dataset.nav = compact ? "compacta" : "expandida";
  const button = document.getElementById("compactar");
  button.setAttribute("aria-expanded", String(!compact));
  button.title = compact ? "Expandir navegação" : "Compactar navegação";
  button.setAttribute("aria-label", button.title);
  fill(button, icon("painel"));
  if (!matchMedia("(max-width: 760px)").matches) setMenuOpen(false);
}

const PALETTES = [
  ["indigo", "Índigo", "#9ba1ff"],
  ["azul", "Azul", "#8bb5ff"],
  ["verde", "Verde", "#82db9c"],
  ["violeta", "Violeta", "#c2a3ff"],
  ["rosa", "Rosa", "#f59ac5"],
  ["vermelho", "Vermelho", "#db867a"],
  ["ambar", "Âmbar", "#e8bf71"],
  ["turquesa", "Turquesa", "#78d7cc"],
  ["preto", "Preto", "#111111"],
  ["neutro", "Grafite", "#5e6775"],
  ["ya-labs", "YABook", "#fa973f"],
];

function renderPalettes() {
  const saved = pref("paleta", "indigo");
  const current = PALETTES.some(([id]) => id === saved) ? saved : "indigo";
  document.documentElement.dataset.palette = current;
  fill(document.getElementById("paletas-opcoes"), ...PALETTES.map(([id, label, color]) => h("button", {
    type: "button", "aria-pressed": String(id === current),
    onclick: () => {
      setPref("paleta", id);
      renderPalettes();
      document.getElementById("paletas").open = false;
      document.querySelector("#paletas summary").focus();
    }
  }, h("span", { class: "paleta-cor", style: `background:${color}`, "aria-hidden": "true" }), label)));
}

function renderTheme() {
  const current = pref("tema", "auto");
  const [, title, iconName] = THEMES.find((t) => t[0] === current) || THEMES[0];
  const button = document.getElementById("tema");
  button.title = title + " (clique para trocar)";
  button.setAttribute("aria-label", button.title);
  fill(button, icon(iconName), h("span", { class: "controle-rotulo" }, ({ auto: "Automático", light: "Claro", dark: "Escuro" })[current] || "Automático"));
  if (current === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = current;
}

function cycleTheme() {
  const index = THEMES.findIndex((t) => t[0] === pref("tema", "auto"));
  setPref("tema", THEMES[(index + 1) % THEMES.length][0]);
  renderTheme();
}

// Leitura ultrapassada por outra espera a mais recente: quem chamou segue já com o estado novo.
function refresh() {
  app.refreshing = readState();
  return app.refreshing;
}

async function readState() {
  const request = app.refreshRequest = (app.refreshRequest || 0) + 1;
  const team = !SNAPSHOT && currentView() === "agentes" ? loadTeam() : null;
  try {
    const reading = api("/api/estado");
    reading.catch(() => {});  // o erro é tratado abaixo, depois do primeiro desenho
    const early = !app.estado && !SNAPSHOT && VIEWS[currentView()].semEstado ? currentView() : null;
    if (early) await render();
    const state = await reading;
    if (request !== app.refreshRequest) return app.refreshing;
    app.estado = state;
    app.cache = {};
    app.formulario?.sync();
    generation += 1;
    document.getElementById("maquina").textContent = app.estado.maquina || "local";
    const open = app.estado.tarefas.filter((t) => t.tipo !== "pergunta" && !["concluido", "arquivado"].includes(t.papel)).length;
    document.getElementById("resumo").textContent = `${open} aberta${open === 1 ? "" : "s"} · ${app.estado.epicos.length} épico${app.estado.epicos.length === 1 ? "" : "s"}`;
    document.getElementById("resumo").title = "Atualizado às " + new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", timeZone: "America/Sao_Paulo" });
    if (early === "testes" && currentView() === early) renderTabs();  // o conteúdo não depende do estado: não pede de novo
    else await render(true);
    loadReminders();  // avisa a pessoa: não espera as outras leituras
    // Só depois da tela desenhada: atividade e fila não são dela e disputariam o servidor.
    Promise.resolve(team?.tudo).then(backgroundReads);
    importLocalBoardFilters();
  } catch (error) {
    if (request !== app.refreshRequest) return app.refreshing;
    const main = document.getElementById("conteudo");
    main.setAttribute("aria-busy", "false");
    main.replaceChildren(h("div", { class: "aviso erro", role: "alert" }, h("p", {}, "Falha ao ler as tarefas: " + error.message),
      h("button", { class: "botao", type: "button", onclick: refresh }, "Tentar novamente")));
  }
}

// Atividade e fila não são a tela pedida: uma por vez, e não a cada gravação.
async function backgroundReads() {
  if (Date.now() - (app.backgroundAt || 0) < BACKGROUND_GAP) return;
  app.backgroundAt = Date.now();
  await loadActivity();
  await loadQueue();
}

// Aba escondida só anota que mudou e relê quando voltar.
function changedOutside() {
  if (app.editando) {
    app.pendente = true;
    if (document.hidden) app.atrasado = true;
    else readOpenForm();
    renderToolbar();
    return;
  }
  if (document.hidden) {
    app.atrasado = true;
    loadReminders();  // o aviso não espera a aba voltar
    return;
  }
  if (app.refreshTimer) return;
  const wait = Math.max(300, (app.refreshedAt || 0) + REFRESH_GAP - Date.now());
  app.refreshTimer = setTimeout(() => {
    app.refreshTimer = null;
    if (app.editando || document.hidden) return changedOutside();
    app.refreshedAt = Date.now();
    refresh();
  }, wait);
}

function backToTab() {
  if (document.hidden || !app.atrasado) return;
  app.atrasado = false;
  app.backgroundAt = 0;
  changedOutside();
}

function listen() {
  const dot = document.getElementById("conexao");
  const connection = (className, message) => {
    dot.className = "ponto " + className; dot.title = message; dot.setAttribute("aria-label", message);
    const status = document.getElementById("conexao-texto");
    status.textContent = SNAPSHOT ? "Cópia estática" : className === "vivo" ? "Ao vivo" : "Reconectando";
    status.title = message;
  };
  if (SNAPSHOT) { connection("", "Cópia estática: dados do momento da exportação"); return; }
  if (!window.EventSource) { connection("offline", "Atualização automática indisponível neste navegador"); return; }
  const source = new EventSource("/api/stream");
  const refreshDecisions = () => loadDecisions().then(() => { if (currentView() === "perguntas") render(); });
  Promise.resolve(app.refreshing).then(() => currentView() === "agentes" && app.equipe?.tudo).then(refreshDecisions);
  source.addEventListener("pronto", () => { connection("vivo", "Atualização automática ativa"); });
  source.addEventListener("sync", (event) => {
    const labels = { local: "Salvo neste PC", sincronizando: "Sincronizando",
      sincronizado: "Sincronizado", revisao: "Sincronização requer revisão" };
    const label = labels[event.data] || "Ao vivo";
    const status = document.getElementById("conexao-texto");
    status.textContent = label;
    status.title = label;
  });
  source.addEventListener("pcs", (event) => {
    const { linhas, alerta } = JSON.parse(event.data), text = document.getElementById("pcs-texto");
    text.hidden = !linhas.length;
    text.textContent = linhas.join("\n");
    text.classList.toggle("alerta", alerta);
  });
  // Aviso que chega com a aba escondida é atendido na volta.
  const chatsChanged = () => {
    if (document.hidden) { app.conversasPerdidas = true; return; }
    loadActivity(); refreshDecisions(); if (currentView() === "conversas") loadChats(); if (currentView() === "fila") loadQueue();
  };
  const queueChanged = () => {
    if (document.hidden) { app.filaPerdida = true; return; }
    if (currentView() !== "agentes") loadQueue();
  };
  source.addEventListener("conversas", chatsChanged);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    const chats = app.conversasPerdidas, queue = app.filaPerdida;
    app.conversasPerdidas = app.filaPerdida = false;
    if (chats) chatsChanged();
    if (queue && !(chats && currentView() === "fila")) queueChanged();
  });
  source.addEventListener("decisoes", refreshDecisions);
  source.addEventListener("fila", queueChanged);
  source.addEventListener("testes", () => { if (currentView() === "testes") render(); });
  source.addEventListener("mudou", changedOutside);
  source.onerror = () => { connection("offline", "Servidor indisponível; tentando reconectar"); };
}

// O botão Voltar do navegador também troca de tela: o card aberto não fica por cima dela.
window.addEventListener("hashchange", () => { leavePanel(false); render(); });

// `?tarefa=<id>` abre o painel da tarefa na carga (link da extensão do VS Code); o hash continua das visões.
function openFromLink() {
  const id = new URLSearchParams(location.search).get("tarefa");
  if (id && !SNAPSHOT) openTask(id);
}

function shortcutIconLegend() {
  const cards = [
    ["usuario", "Pessoal"], ["bandeira", "Prioridade, P1 é a mais urgente"], ["escala", "Tamanho"], ["etiqueta", "Código do chamado"], ["camadas", "Código do projeto"],
    ["clipe", "Documentos ou anexos"], ["corrente", "Links"], [LEVEL.epico[2], "Épico"],
    [LEVEL.historia[2], "História, descrição ou anotação"], [LEVEL.tarefa[2], "Tarefa"],
    ["relacoes", "Pai ou tarefa relacionada"], ["repo", "Código ou repositório"], ["github", "Issue no GitHub"],
    ["cadeado", "Informação confidencial"], ["pergunta", "Pergunta ou pendência"],
    ["seta", "Próximo passo"], ["seta", "Rodada de ajustes", "legenda-retorno"],
    ["descer", "Ir para as filhas no card aberto"],
    ["olho", "Visível no quadro"], ["olho-fechado", "Oculto no quadro"],
    ["ficha", "Prazo no card ou tempo de espera"], ["calendario", "Data ou prazo"],
  ];
  const states = [
    ["aberto", "Aberta", "estado-aberto"], ["fechado", "Concluída", "titulo-concluido"],
    ["arquivado", "Arquivada", "estado-arquivado"], ["alerta", "Prazo em atraso"], ["pausa", "Agente parado"],
    [h("span", { class: "status papel-ativo" }), "Etapa no quadro"],
    [h("span", { class: "ponto vivo" }), "Conexão ativa"],
    [h("span", { class: "ponto offline" }), "Reconectando"],
  ];
  const views = menuOrder().map(name => [VIEWS[name].icone, VIEWS[name].titulo]);
  const actions = [
    ["busca", "Buscar"], ["filtro", "Filtros"], ["painel", "Abrir ou recolher a navegação"],
    ["ajuda", "Atalhos e legenda"], ["sino", "Lembretes"], ["lista", "Lista completa de conversas"], ["editar", "Editar"], ["salvar", "Salvar"],
    ["desfazer", "Sair da edição ou descartar"], ["copiar", "Copiar"], ["check", "Aplicar ou confirmar"],
    ["campos", "Campos e metadados"], ["camadas", "Agrupamento ou rateio"], ["fixar", "Fixar ou soltar um documento"], ["alvo", "Saldo ou calibração"],
    ["laptop", "Máquina ou horas extras"], ["mais", "Outras informações"], ["fechar", "Fechar"],
    [h("span", { class: "paleta-amostra" }), "Paleta de cores"],
    ...THEMES.map(([, title, symbol]) => [symbol, title]),
  ];
  const groups = [
    ["Nos cards", cards], ["Situação", states], ["Navegação", views], ["Ações e ferramentas", actions],
  ];
  return h("section", { class: "legenda-icones", "aria-labelledby": "legenda-icones-titulo" },
    h("h3", { id: "legenda-icones-titulo" }, "Legenda de ícones"),
    groups.map(([title, entries]) => h("section", { class: "legenda-grupo" },
      h("h4", {}, title),
      h("ul", { class: "legenda-itens" }, entries.map(([symbol, description, className]) => h("li", {},
        h("span", { class: "legenda-simbolo", "aria-hidden": "true" },
          typeof symbol === "string" ? icon(symbol, className) : symbol), description))))));
}

function showShortcuts() {
  if (!leaveCard()) return;
  showPanel(h("h2", {}, "Atalhos de teclado"), h("p", { class: "vazio" }, "Disponíveis quando você não estiver preenchendo um campo."),
    h("dl", { class: "atalhos" },
      h("dt", {}, h("kbd", {}, "/")), h("dd", {}, "Focar o filtro da visão"),
      h("dt", {}, h("kbd", {}, "Alt"), " + ", h("kbd", {}, "número")), h("dd", {}, "Abrir a tela, na ordem do menu: "
        + menuOrder().slice(0, 10).map((name, index) => `${(index + 1) % 10} ${VIEWS[name].titulo}`).join(" · ")),
      h("dt", {}, h("kbd", {}, "←"), " / ", h("kbd", {}, "→"), " / ", h("kbd", {}, "↑"), " / ", h("kbd", {}, "↓")), h("dd", {}, "Trocar de visão com o foco na navegação"),
      h("dt", {}, h("kbd", {}, "Home"), " / ", h("kbd", {}, "End")), h("dd", {}, "Ir à primeira ou à última tela visível no menu"),
      h("dt", {}, h("kbd", {}, "Enter"), " / ", h("kbd", {}, "Espaço")), h("dd", {}, "Abrir o card em foco"),
      h("dt", {}, h("kbd", {}, "Esc")), h("dd", {}, "Fechar o painel e voltar ao item de origem"),
      window.Paineis?.mesa ? [h("dt", {}, h("kbd", {}, "\\")), h("dd", {}, "Fechar os painéis abertos ou trazê-los de volta"),
        h("dt", {}, h("kbd", {}, "F6")), h("dd", {}, "Passar o foco entre os painéis e a tela")] : null,
      h("dt", {}, h("kbd", {}, "?")), h("dd", {}, "Mostrar esta ajuda")),
    shortcutIconLegend());
}

document.addEventListener("keydown", (event) => {
  if (event.defaultPrevented || event.isComposing) return;
  // Com o visualizador aberto, o próprio <dialog> trata Esc e as setas; o painel por trás fica intacto.
  if (app.visualizador) return;
  if (event.key === "Escape" && app.menuOpen) { event.preventDefault(); setMenuOpen(false, true); return; }
  if (event.key === "Escape" && !document.getElementById("painel").hidden) {
    // Uma coisa por vez: o menu e os filtros abertos fecham antes da folha.
    if (document.querySelector(":popover-open, .barra-filtro.filtros-abertos")) return;
    event.preventDefault();
    if (!closeListMenu()) leavePanel();
    return;
  }
  const target = event.target instanceof Element ? event.target : null;
  if (target && target.closest("input, textarea, select, [contenteditable]:not([contenteditable=false])")) return;
  if (event.ctrlKey || event.metaKey) return;
  if (event.altKey) {
    if (!event.shiftKey && /^[0-9]$/.test(event.key)) {
      event.preventDefault();
      if (!leaveCard()) return;
      setMenuOpen(false); closePanel(false); location.hash = menuOrder()[(Number(event.key) + 9) % 10];
    }
    return;
  }
  if (event.key === "/" && !event.shiftKey) {
    const filter = document.getElementById("filtro");
    if (filter.closest(".filtro").hidden) return;
    event.preventDefault();
    if (sheetCovers(filter)) {
      if (!leaveCard()) return;
      closePanel(false);
    }
    filter.focus(); filter.select();
  } else if (event.key === "?") { event.preventDefault(); showShortcuts(); }
});
// O menu aberto num painel (Opções ou Trocar). Ele já fecha com o toque fora dele; aqui, com Esc e a folha aberta.
function closeListMenu() {
  const menu = document.querySelector(".pn:not([hidden]) :is(.pn-menu, .pn-troca):not([hidden])");
  if (!menu) return false;
  const opener = menu.closest(".pn").querySelector('[aria-haspopup="menu"][aria-expanded="true"]');
  document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: -1 }));
  opener?.focus();
  return true;
}

// Clicar numa área vazia da tela fecha a folha. Um controle só faz o que é dele, e num painel nada a fecha.
const KEEPS_SHEET = "#painel-borda, .pn, .pn-atalho, .card, .filtro-ativo-rotulo, a, button, input, select, textarea, label, summary, .quadro-ocultas, #opcoes, "
  + "[role=button], [role=menu], [role=menuitem], [role=menuitemradio], [role=option], [role=tab], [popover]";
document.addEventListener("click", (event) => {
  const panel = document.getElementById("painel");
  if (app.abrindoPainel) { app.abrindoPainel = false; return; }
  if (app.visualizador || event.composedPath().some(node => node instanceof Element && node.matches("dialog.visualizador, .menu-codigo-tarefa"))) return;
  if (panel.hidden || event.composedPath().includes(panel) || event.composedPath().some((node) => node instanceof Element && node.matches(KEEPS_SHEET))) return;
  leavePanel(false);
});
document.addEventListener("DOMContentLoaded", () => {
  renderTheme();
  renderPalettes();
  document.addEventListener("click", (event) => {
    const picker = document.getElementById("paletas");
    if (!picker.contains(event.target)) picker.open = false;
  });
  document.getElementById("paletas").addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault(); event.stopPropagation();
      document.getElementById("paletas").open = false;
      document.querySelector("#paletas summary").focus();
    }
  });
  setMenuOpen(false);
  document.getElementById("menu-visoes").addEventListener("click", () => setMenuOpen(!app.menuOpen));
  renderNavigation();
  document.getElementById("compactar").addEventListener("click", () => {
    const next = document.documentElement.dataset.nav === "compacta" ? "expandida" : "compacta";
    if (currentView() === "conversas") { app.navConversas = next === "expandida"; renderNavigation(); return; }
    app.navPreference = next;
    try { localStorage.setItem("yabook.navegacao", next); } catch (error) { /* sem armazenamento persistente */ }
    document.documentElement.dataset.nav = next;
    renderNavigation();
  });
  new ResizeObserver(placePanel).observe(document.querySelector(".navegacao"));
  matchMedia("(max-width: 1190px)").addEventListener("change", renderNavigation);
  matchMedia("(max-width: 760px)").addEventListener("change", renderNavigation);
  const skip = document.querySelector(".pular-conteudo");
  if (skip) skip.addEventListener("click", (event) => {
    event.preventDefault();
    document.getElementById("conteudo").focus();
  });
  document.getElementById("tema").addEventListener("click", cycleTheme);
  const help = document.getElementById("ajuda");
  if (help) {
    help.prepend(icon("ajuda"));
    help.addEventListener("click", showShortcuts);
  }
  const filter = document.getElementById("filtro");
  filter.before(icon("busca"));
  document.getElementById("alternar-filtros").prepend(icon("filtro"));
  document.getElementById("limpar-filtros")?.prepend(icon("desfazer"));
  filter.addEventListener("input", () => { app.busca = filter.value; clearTimeout(app.buscaTimer); app.buscaTimer = setTimeout(render, 150); });
  document.addEventListener("keydown", docKeys);
  app.rascunho = loadDraft();
  window.addEventListener("beforeunload", event => {
    if (!Object.keys(app.anexosRascunho).length && !noteDirty()) return;
    event.preventDefault();
    event.returnValue = "";
  });
  app.editando = !SNAPSHOT && draftCount() > 0;
  setInterval(refreshChangeTimes, 60000);
  setInterval(() => { if (!document.hidden) loadActivity(); }, 60000);  // "trabalhando" expira sem gravar nada
  document.addEventListener("visibilitychange", refreshChangeTimes);
  document.addEventListener("visibilitychange", teamBack);
  document.addEventListener("visibilitychange", backToTab);
  document.addEventListener("visibilitychange", rereadFailed);
  refresh().then(openFromLink);
  listen();
  // Sem PWA: remove o service worker e o cache deixados pelas versões antigas.
  if (!SNAPSHOT && "serviceWorker" in navigator) {
    navigator.serviceWorker.getRegistrations().then((list) => list.forEach((r) => r.unregister())).catch(() => {});
    if ("caches" in window) caches.keys().then((keys) => keys.forEach((k) => caches.delete(k))).catch(() => {});
  }
});

// Edição -----------------------------------------------------------------------
// Rascunho local: {tarefas: {id: {revision, campos, unset, registro}}, colunas: {id: nome}, complementos: [], correcoes: []}.
function emptyDraft() {
  return { tarefas: {}, colunas: {}, complementos: [], correcoes: [] };
}

function loadDraft() {
  try { return Object.assign(emptyDraft(), JSON.parse(localStorage.getItem("yabook.rascunho") || "{}")); } catch (error) { return emptyDraft(); }
}

function persistDraft() {
  app.draftVersion = (app.draftVersion || 0) + 1;
  app.formulario?.sync();
  try { localStorage.setItem("yabook.rascunho", JSON.stringify(app.rascunho)); } catch (error) { /* sem armazenamento: rascunho só na memória */ }
}

function draftCount() {
  const d = app.rascunho || emptyDraft();
  return new Set([...Object.keys(d.tarefas), ...Object.keys(app.anexosRascunho)]).size
    + Object.keys(d.colunas).length + d.complementos.length + (d.correcoes || []).length;
}

function effectiveState() {
  const estado = app.estado;
  if (!app.editando || !draftCount()) return estado;
  const cached = app.cache.effective;
  if (cached && cached.source === estado && cached.version === app.draftVersion) return cached.value;
  const roles = Object.fromEntries(estado.colunas.map((c) => [c.id, c.papel]));
  const tarefas = estado.tarefas.map((t) => {
    const entry = app.rascunho.tarefas[t.id];
    if (!entry) return t;
    const merged = { ...t, ...entry.campos, editado: true };
    for (const key of entry.unset || []) delete merged[key];
    for (const [key, value] of Object.entries(entry.campos)) if (value === null) delete merged[key];
    if (entry.arquivar) merged.coluna = estado.colunas.find(c => c.papel === "arquivado").id;
    merged.papel = roles[merged.coluna];
    return merged;
  });
  const colunas = estado.colunas.map((c) => (app.rascunho.colunas[c.id] ? { ...c, nome: app.rascunho.colunas[c.id] } : c));
  const value = { ...estado, tarefas, colunas };
  app.cache.effective = { source: estado, version: app.draftVersion, value };
  return value;
}

function draftTask(id, campos, extra = {}, base = null) {
  if (app.salvando) return;
  const original = app.estado.tarefas.find((t) => t.id === id);
  const entry = app.rascunho.tarefas[id] || { revision: base || original.revision, campos: {}, unset: [] };
  if (base && base !== original.revision) entry.revision = base;  // feito sobre um card já mudado por outra ponta: salvar avisa do conflito
  Object.assign(entry.campos, campos);
  Object.assign(entry, extra);
  app.rascunho.tarefas[id] = entry;
  persistDraft();
}

function clearDrop() {
  document.querySelectorAll(".alvo, .inserir-antes, .inserir-depois").forEach((node) => {
    node.classList.remove("alvo", "inserir-antes", "inserir-depois");
  });
}

function indicateDrop(event) {
  if (!app.dragId) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "move";
  const column = event.currentTarget;
  const nodes = columnCardNodes(column, app.dragId);
  const before = nodes.find((n) => { const rect = n.getBoundingClientRect(); return event.clientY < rect.top + rect.height / 2; });
  const marker = before || nodes[nodes.length - 1];
  const cls = before ? "inserir-antes" : "inserir-depois";
  if (!column.classList.contains("alvo") || (marker && !marker.classList.contains(cls))) {
    clearDrop();
    column.classList.add("alvo");
    if (marker) marker.classList.add(cls);
  }
}

function dropCard(event, columnId, cards) {
  if (app.salvando) return;
  event.preventDefault();
  const id = event.dataTransfer.getData("text/plain");
  clearDrop();
  app.dragId = null;
  const others = cards.filter((t) => t.id !== id);
  let position = others.length;
  columnCardNodes(event.currentTarget, id).forEach((node, index) => {
    const box = node.getBoundingClientRect();
    if (position === others.length && event.clientY < box.top + box.height / 2) position = index;
  });
  moveCard(id, columnId, cards, position);
}

// Move o card no rascunho, ao arrastar ou pela lista de colunas; `true` quando ele mudou de lugar.
// `cards` são os da coluna na tela e `position`, o lugar entre eles; sem os dois, o card vai para o fim da coluna.
async function moveCard(id, columnId, cards = [], position = 0) {
  if (app.salvando) return;
  const state = effectiveState();
  const moving = state.tarefas.find(t => t.id === id && t.tipo !== "pergunta");
  if (!moving) return;
  if (app.rascunho.tarefas[id]?.arquivar) return;
  if (roleOf(columnId) === "arquivado" && moving.papel !== "arquivado") {
    if (!cardOpen(id)) openTask(id);
    announce("Use Arquivar no card e informe o motivo.");
    return;
  }
  // Card do grupo Em espera solto na coluna em que está gravado: nada muda na tela, então a ordem também não.
  if (moving.coluna === columnId && !cards.some((t) => t.id === id)) return;
  const others = cards.filter((t) => t.id !== id);
  const ordered = [...others.slice(0, position), { id }, ...others.slice(position)];
  if (pref("quadro.ordem", "recentes") !== "manual") {
    if (moving.coluna === columnId) {
      if (!ordered.every((t, i) => t.id === cards[i]?.id)) announce("Para reordenar na coluna, selecione Ordenar: manual.");
      return;
    }
    draftTask(id, { coluna: columnId });
    return finishMove(movedNotice(moving, columnId));
  }
  if (moving.nivel === "epico") {
    if (moving.coluna === columnId) return;
    draftTask(id, { coluna: columnId });
    return finishMove("Épico movido no rascunho. Salve para gravar.");
  }
  // Não normalizar a numeração quando a sequência visível não mudou.
  if (moving.coluna === columnId && ordered.every((t, i) => t.id === cards[i]?.id)) return;
  const all = state.tarefas.filter((t) => t.coluna === columnId && t.tipo !== "pergunta" && t.nivel !== "epico").sort(byOrder);
  const destination = all.filter((t) => t.id !== id);
  const anchor = others[position];
  const previous = others[position - 1];
  const insertAt = anchor ? destination.findIndex((t) => t.id === anchor.id)
    : previous ? destination.findIndex((t) => t.id === previous.id) + 1 : destination.length;
  destination.splice(insertAt, 0, moving);
  if (moving.coluna === columnId && destination.every((t, i) => t.id === all[i]?.id)) return;
  const before = destination[insertAt - 1], after = destination[insertAt + 1];
  const low = before ? (before.ordem || 0) : null;
  const high = after ? (after.ordem || 0) : null;
  const order = low === null ? (high === null ? 1 : high - 1)
    : high === null ? low + 1 : high - low > 1 ? low + 1 : null;
  // Aproveitar espaços entre ordinais; renumerar só se não houver inteiro livre.
  const changes = order === null ? destination.map((t, i) => [t, i + 1]) : [[moving, order]];
  changes.forEach(([current, ordinal]) => {
    const campos = {};
    if (current.coluna !== columnId) campos.coluna = columnId;
    if ((current.ordem || 0) !== ordinal) campos.ordem = ordinal;
    if (Object.keys(campos).length) draftTask(current.id, campos);
  });
  return finishMove(movedNotice(moving, columnId));
}

async function finishMove(notice) {
  const drawn = render();
  announce(notice);
  await drawn;
  return true;
}

function movedNotice(task, columnId) {
  return "Tarefa movida no rascunho. Salve para gravar." + (task.aguardando && roleOf(columnId) === "pronto"
    ? " Ela segue em Em espera, no Backlog, até você retirar o Aguardando." : "");
}

function renameColumn(column) {
  if (app.salvando || !leaveCard()) return;
  const input = h("input", { name: "nome-coluna", value: column.nome, required: true, autocomplete: "off" });
  const form = h("form", { class: "formulario", onsubmit: async (event) => {
    event.preventDefault();
    if (app.salvando) return;
    const name = input.value.trim();
    if (!name) { input.setCustomValidity("Informe um nome para a coluna."); input.reportValidity(); return; }
    const original = app.estado.colunas.find((c) => c.id === column.id);
    if (name === original.nome) delete app.rascunho.colunas[column.id];
    else app.rascunho.colunas[column.id] = name;
    persistDraft();
    closePanel(false);
    await render();
    announce("Nome da coluna atualizado no rascunho. Salve para gravar.");
  } },
    h("label", { class: "campo" }, h("span", {}, "Nome da coluna"), input),
    h("p", { class: "vazio" }, "O papel da coluna permanece o mesmo. A mudança será gravada ao salvar o rascunho."),
    h("button", { class: "botao primario", type: "submit" }, icon("check"), "Aplicar ao rascunho"));
  input.addEventListener("input", () => input.setCustomValidity(""));
  showPanel(h("h2", {}, "Renomear coluna"), form);
  input.focus({ preventScroll: true });
  input.select();
}

function archiveAction(task, detail = {}) {
  const reason = app.rascunho.tarefas[task.id]?.arquivar;
  if (reason) return h("p", { class: "aviso" }, "Arquivamento no rascunho. Use Salvar para gravar.");
  if (roleOf(task.coluna) === "arquivado" || !effectiveState().colunas.some(c => c.papel === "arquivado")) return null;
  const confirm = h("button", { type: "submit", class: "botao", disabled: true }, "Arquivar no rascunho");
  const input = h("textarea", { rows: 3, name: "motivo", required: true, oninput: (e) => {
    confirm.disabled = !e.target.value.trim();
  } });
  return h("details", { class: "material-editar recolhivel" },
    h("summary", {}, icon("arquivado"), "Arquivar"),
    h("form", { class: "formulario", onsubmit: (e) => {
      e.preventDefault();
      const reason = input.value.trim();
      if (!reason || !app.editando || app.salvando) return;
      draftTask(task.id, {}, { arquivar: reason }, detail.base);
      input.value = "";
      leavePanel();
      render();
      announce("Arquivamento no rascunho. Use Salvar para gravar.");
    } },
    h("label", { class: "campo" }, h("span", {}, "Motivo"), input), confirm));
}

// Campos do formulário do card. Cada um vira um texto só, para comparar o que está na tela, no rascunho e gravado.
const FORM_FIELDS = ["titulo", "descricao", "relatorio_conclusao", "coluna", "prazo", "prioridade", "size", "proximo_passo", "ficha", "aguardando", "projeto",
  "demanda", "issue", "nivel", "pai", "assunto", "tipo_trabalho", "pessoal", "assuntos_secundarios", "dependencias", "registro"];
const FORM_LISTS = ["assuntos_secundarios", "dependencias"];

function fieldText(name, value) {
  if (name === "assuntos_secundarios") value = (value || []).filter((ref) => app.estado.assuntos?.some((item) => item.id === ref));
  if (FORM_LISTS.includes(name)) return [...(value || [])].sort().join("\n");
  if (name === "issue") return (value || []).join(", ");
  if (name === "pessoal") return value == null ? "auto" : value ? "sim" : "nao";
  return String(value ?? "").replace(/\r\n?/g, "\n");
}

function fieldValue(name, text) {
  const list = (items) => items.length ? items : null;
  if (FORM_LISTS.includes(name)) return list(text.split("\n").filter(Boolean));
  if (name === "issue") return list(text.split(",").map((item) => item.trim()).filter(Boolean));
  if (name === "prioridade" || name === "size") return Number(text) || null;
  if (name === "pessoal") return text === "auto" ? null : text === "sim";
  return text.trim() || null;
}

// O formulário grava só o campo em que a pessoa mexeu (`stage`). Os outros seguem o rascunho e o gravado (`sync`):
// a mudança feita no Quadro, ou a que chegou de outra ponta, aparece aqui e não é desfeita.
function formFields(form, detail, id) {
  const names = FORM_FIELDS.filter((name) => form.elements[name]);
  const read = (name) => FORM_LISTS.includes(name) ? new FormData(form).getAll(name).sort().join("\n") : form.elements[name].value.replace(/\r\n?/g, "\n");
  const saved = (name) => {
    if (name === "relatorio_conclusao") return fieldText(name, detail.data.relatorio_conclusao);
    return fieldText(name, app.estado.tarefas.find((t) => t.id === id)?.[name === "pessoal" ? "pessoal_marcado" : name]);
  };
  const wanted = (name) => {
    const entry = app.rascunho.tarefas[id];
    if (name === "registro") return fieldText(name, entry?.registro);
    if (entry?.unset?.includes(name)) return fieldText(name, null);
    return entry && name in entry.campos ? fieldText(name, entry.campos[name]) : saved(name);
  };
  const halfDate = (name) => name === "prazo" && form.elements.prazo.validity.badInput;
  const focused = (name) => document.activeElement?.name === name && form.contains(document.activeElement);
  // Tudo o que o card guarda e este formulário não refaz: anotações, links, anexos, histórico e o que vier a existir.
  // `ordem` vem do Quadro, relido junto, e `atualizada` muda em toda gravação.
  const redone = new Set([...names.filter((name) => name !== "registro"), "ordem", "atualizada"]);
  const outside = ({ data, body }) => JSON.stringify([body || "", Object.entries(data).filter(([key]) => !redone.has(key)).sort(([a], [b]) => a < b ? -1 : 1)]);
  const opened = outside(detail);
  let next = null, stuck = false;  // a revisão nova espera todos os campos a mostrarem; `stuck`: a pessoa escreveu sobre um valor que não viu
  const write = (name, text) => {
    const field = form.elements[name], chosen = text.split("\n");
    if (name === "assuntos_secundarios") {
      for (const box of form.querySelectorAll('[name="assuntos_secundarios"]')) box.checked = chosen.includes(box.value);
      return;
    }
    if (field.options) for (const value of name === "dependencias" ? chosen.filter(Boolean) : [text]) {
      if ([...field.options].some((option) => option.value === value)) continue;
      const state = effectiveState();  // a opção que passou a existir depois de o card abrir
      field.append(h("option", { value }, state.tarefas.find((t) => t.id === value)?.titulo || state.colunas.find((c) => c.id === value)?.nome || value));
    }
    if (name === "dependencias") for (const option of field.options) option.selected = chosen.includes(option.value);
    else field.value = text;
  };
  const shown = Object.fromEntries(names.map((name) => [name, read(name)]));
  const known = Object.fromEntries(names.map((name) => [name, wanted(name)]));
  const stageField = (name, text) => {
    const value = fieldValue(name, text);
    const entry = app.rascunho.tarefas[id] ||= { revision: detail.base || app.estado.tarefas.find((t) => t.id === id).revision, campos: {}, unset: [] };
    if (name === "registro") {
      if (value) entry.registro = value; else delete entry.registro;
      return;
    }
    if (entry.unset) entry.unset = entry.unset.filter((key) => key !== name);
    // Título vazio não vale: fica o gravado.
    if (name === "titulo" && !value || fieldText(name, value).trim() === saved(name).trim()) { delete entry.campos[name]; return; }
    if (name === "coluna" && value !== entry.campos.coluna) delete entry.campos.ordem;
    entry.campos[name] = value;
  };
  return {
    id, detail,
    stage() {
      // Data pela metade chega vazia: fica o prazo que o card tinha, para não apagar o gravado.
      const touched = names.filter((name) => !halfDate(name) && read(name) !== shown[name]);
      if (!touched.length) return;
      for (const name of touched) {
        if (wanted(name) !== known[name]) stuck = true;
        shown[name] = read(name);
        stageField(name, shown[name]);
        known[name] = wanted(name);  // o texto fica como a pessoa digitou, com o espaço do fim
      }
      if (stuck) app.rascunho.tarefas[id].revision = detail.base;  // salvar avisa do conflito
      dropEmptyEntry(id);
      persistDraft();
    },
    // O card foi relido. A base do rascunho só avança se nada fora do formulário mudou.
    reread(fresh) {
      next = outside(fresh) === opened ? fresh.revision : null;
      detail.data.relatorio_conclusao = fresh.data.relatorio_conclusao;
      this.sync();
    },
    // O campo com o cursor não muda debaixo da pessoa: espera ela sair dele.
    sync() {
      if (app.salvando) return;
      let waiting = false;
      for (const name of names) {
        const text = wanted(name);
        if (text === known[name]) continue;
        if (halfDate(name) || focused(name)) { waiting = true; continue; }
        known[name] = text;
        write(name, text);
        shown[name] = read(name);
      }
      if (next && !waiting && !stuck) { detail.base = next; next = null; }
    },
  };
}

// Em edição o Quadro não se relê sozinho. O card aberto, sim: o campo não tocado mostra o que está gravado agora.
function readOpenForm() {
  if (app.formularioEspera) return;
  app.formularioEspera = setTimeout(async () => {
    app.formularioEspera = null;
    const open = app.formulario, request = app.formularioLeitura = (app.formularioLeitura || 0) + 1;
    const current = () => app.formulario === open && request === app.formularioLeitura && app.editando && !app.salvando && cardOpen(open?.id);
    if (!current()) return;
    app.formularioLidoEm = Date.now();
    try {
      const [state, fresh] = await Promise.all([api("/api/estado"), api("/api/tarefa/" + encodeURIComponent(open.id))]);
      const task = state.tarefas.find((t) => t.id === open.id);
      if (!task || !current()) return;
      if (task.revision !== fresh.revision) return readOpenForm();  // gravaram entre as duas leituras
      app.estado = { ...app.estado, tarefas: app.estado.tarefas.map((t) => t.id === open.id ? task : t) };
      app.cache = {};
      app.rascunhoDigitado = true;  // o Quadro acompanha ao fechar o card
      open.reread(fresh);
    } catch (error) { /* sem leitura, os campos ficam como estão, e salvar confere a revisão */ }
  }, Math.max(300, (app.formularioLidoEm || 0) + REFRESH_GAP - Date.now()));
}

function editForm(task, detail) {
  const id = task.id;
  const original = app.estado.tarefas.find((t) => t.id === id);
  const parents = app.estado.tarefas.filter((t) => t.id !== id && ["epico", "historia"].includes(t.nivel));
  const entry = app.rascunho.tarefas[id];
  const marked = fieldText("pessoal", entry && "pessoal" in entry.campos ? entry.campos.pessoal : task.pessoal_marcado);
  const field = (name, labelText, input) => h("label", { class: "campo" }, h("span", {}, labelText), input);
  const form = h("form", { class: "formulario", oninput: (e) => {
    // O que a pessoa digita já fica no rascunho: Esc, clique fora ou outra tela não apagam o texto.
    if (app.salvando) return;
    app.formulario.stage();
    app.rascunhoDigitado = true;
    renderToolbar();
  }, onfocusout: () => app.formulario.sync(), onsubmit: (e) => {
    e.preventDefault();
    if (app.salvando) return;
    app.formulario.stage();
    leavePanel();
    render();
    announce("Rascunho atualizado. Use Salvar para gravar as alterações.");
  } },
    h("h2", { style: "margin:0" }, "Editar tarefa"),
    h("p", { class: "vazio", style: "margin:0" }, "O que você digita fica no rascunho, mesmo se fechar o card. Para gravar, use Salvar na barra de filtros."),
    field("titulo", "Título", h("input", { name: "titulo", value: task.titulo, required: true })),
    field("descricao", "Descrição (objetivo e escopo em Markdown)", h("textarea", { name: "descricao", rows: 5 }, task.descricao || "")),
    field("relatorio_conclusao", "Relatório de conclusão", h("textarea", { name: "relatorio_conclusao", rows: 6,
      placeholder: "O que foi entregue, como foi feito e o que foi validado." }, task.relatorio_conclusao || "")),
    field("coluna", "Coluna", h("select", { name: "coluna" },
      effectiveState().colunas.filter(c => c.papel !== "arquivado" || c.id === original.coluna)
        .map(c => h("option", { value: c.id, selected: c.id === (app.rascunho.tarefas[id]?.arquivar
          ? app.rascunho.tarefas[id]?.campos.coluna || original.coluna : task.coluna) }, c.nome)))),
    h("div", { class: "campos-linha" },
      field("prazo", "Prazo", h("input", { name: "prazo", type: "date", value: task.prazo || "" })),
      field("prioridade", "Prioridade", h("select", { name: "prioridade" }, h("option", { value: "" }, noPriorityLabel(task, "Sem prioridade")),
        PRIORITIES.map((n) => h("option", { value: String(n), selected: task.prioridade === n }, `P${n}` + ({ 1: " · mais urgente", 5: " · menos urgente" }[n] || ""))))),
      field("size", "Tamanho (entrega com agentes)", h("select", { name: "size" }, h("option", { value: "" }, "Sem tamanho"),
        [1, 2, 3, 4, 5].map((n) => h("option", { value: String(n), selected: task.size === n }, String(n)))))),
    field("proximo_passo", "Próximo passo", h("textarea", { name: "proximo_passo", rows: 2 }, task.proximo_passo || "")),
    field("ficha", "Texto na observação da ficha (curto, ex.: tela de clientes em atraso)", h("input", { name: "ficha", value: task.ficha || "" })),
    field("aguardando", "Aguardando (de quem ou do quê; vazio encerra a espera)", h("input", { name: "aguardando", value: task.aguardando || "", placeholder: "ex.: validação de QA" })),
    h("div", { class: "campos-linha" },
      field("projeto", "Projeto", h("input", { name: "projeto", value: task.projeto || "" })),
      field("demanda", label("demanda"), h("input", { name: "demanda", value: task.demanda || "" }))),
    field("issue", "Issues (dono/repo#n, separadas por vírgula)", h("input", { name: "issue", value: (task.issue || []).join(", ") })),
    h("div", { class: "campos-linha" },
      field("nivel", "Nível", h("select", { name: "nivel" }, [["", "—"], ["epico", "Épico"], ["historia", "História"], ["tarefa", "Tarefa"]]
        .map(([v, n]) => h("option", { value: v, selected: (task.nivel || "") === v }, n)))),
      field("pai", "Faz parte de", h("select", { name: "pai" }, h("option", { value: "" }, "—"),
        parents.map((p) => h("option", { value: p.id, selected: p.id === task.pai }, `${p.nivel === "epico" ? "Épico" : "História"}: ${p.titulo}`)))),
      app.estado.assuntos?.length ? field("assunto", "Assunto", h("select", { name: "assunto" },
        h("option", { value: "" }, task.pai ? "O mesmo do pai" : "Sem assunto"),
        app.estado.assuntos.map((item) => h("option", { value: item.id, selected: item.id === task.assunto }, item.nome)))) : null,
      field("tipo_trabalho", "Tipo de trabalho", h("select", { name: "tipo_trabalho" }, h("option", { value: "" }, "Sem tipo"),
        WORK_TYPES.map(([value, name]) => h("option", { value, selected: value === task.tipo_trabalho }, name)))),
      field("pessoal", "Pessoal", h("select", { name: "pessoal" }, [["auto", "Automático"], ["sim", "Sim"], ["nao", "Não"]]
        .map(([v, n]) => h("option", { value: v, selected: marked === v }, n))))),
    app.estado.assuntos?.length ? h("fieldset", { class: "campo campo-marcar" }, h("legend", {}, "Também mexe em (opcional)"),
      app.estado.assuntos.map((item) => h("label", {}, h("input", { type: "checkbox", name: "assuntos_secundarios", value: item.id,
        checked: Boolean(task.assuntos_secundarios?.includes(item.id)) }), item.nome))) : null,
    field("dependencias", "Dependências (selecione com Ctrl ou ⌘ para múltiplas tarefas)", h("select",
      { name: "dependencias", multiple: true, size: 5 },
      [...new Set([...(task.dependencias || []), ...effectiveState().tarefas
        .filter(t => t.id !== id && t.tipo !== "pergunta" && t.papel !== "arquivado").map(t => t.id)])].map(ref => {
        const target = effectiveState().tarefas.find(t => t.id === ref);
        const caption = target ? [target.numero ? `@${target.numero}` : null, target.titulo].filter(Boolean).join(" · ") : ref;
        return h("option", { value: ref, selected: (task.dependencias || []).includes(ref) },
          caption + (!target || target.papel === "arquivado" ? " · indisponível" : ""));
      }))),
    field("registro", "Acrescentar ao registro", h("textarea", { name: "registro", rows: 2 }, (app.rascunho.tarefas[id] || {}).registro || "")),
    h("div", { class: "filtros" }, h("button", { class: "botao primario", type: "submit" }, "Aplicar ao rascunho")));
  app.formulario = formFields(form, detail, id);
  return form;
}

function toggleWindow(day, entry, ignored) {
  if (app.salvando) return;
  const corrections = app.rascunho.correcoes || [];
  app.rascunho.correcoes = corrections.filter((c) => !(c.data === day && c.janela === entry.janela && c.tarefa === entry.tarefa));
  if (ignored !== entry.ignorar) app.rascunho.correcoes.push({ data: day, janela: entry.janela, tarefa: entry.tarefa, ignorar: ignored });
  persistDraft();
  render();
}

// Tarefas abertas que podem receber uma janela; sem estado completo, nenhuma.
function windowTargets() {
  try { return (effectiveState().tarefas || []).filter((t) => t.tipo !== "pergunta" && !CLOSED.includes(t.papel)); } catch (e) { return []; }
}

// Mover janela: correção reversível que leva a janela capturada para a tarefa certa, sem duplicar tempo.
function moveWindow(day, entry, target) {
  if (app.salvando) return;
  app.rascunho.correcoes = (app.rascunho.correcoes || []).filter((c) => !(c.data === day && c.janela === entry.janela && c.tarefa === entry.tarefa));
  if (target) app.rascunho.correcoes.push({ data: day, janela: entry.janela, tarefa: entry.tarefa, para: target });
  persistDraft();
  render();
}

// Relê o card aberto quando a tela entra na edição ou sai dela. Também lê o que mudou desde que ele foi aberto.
function reloadCard() {
  if (app.folha?.startsWith("card:") && sheetOpen()) return openTask(app.folha.slice("card:".length), null, { recarga: true });
}

function startEditing() {
  if (!leaveCard()) return;
  app.editando = true;
  render();
  reloadCard();
}

function draftExitLabel(count) {
  return count ? "Descartar" : "Sair";
}

function draftExitButton(attrs, count = draftCount()) {
  return h("button", { class: "botao", type: "button", disabled: !!app.salvando, onclick: discardDraft, ...attrs },
    icon("desfazer"), h("span", {}, draftExitLabel(count)));
}

function renderToolbar() {
  const bar = document.getElementById("edicao");
  const filterBar = document.querySelector(".barra-filtro");
  filterBar.classList.toggle("editando", !!app.editando);
  let help = filterBar.querySelector(".edicao-ajuda");
  if (app.editando && !help) {
    help = h("div", { class: "edicao-ajuda" }, "Rascunho no navegador. Abra um card para editar ou mover pela coluna; Salvar grava as alterações.");
    filterBar.append(help);
  } else if (!app.editando && help) help.remove();
  if (SNAPSHOT || !TOKEN) { bar.replaceChildren(); return; }
  const count = draftCount();
  const panelExit = document.getElementById("painel-descartar");
  if (panelExit) {
    panelExit.disabled = !!app.salvando;
    panelExit.lastElementChild.textContent = draftExitLabel(count);
  }
  lockCard();
  const items = app.editando ? [
    app.pendente ? h("span", { class: "selo cor-orange", title: "Salve ou descarte para ver as mudanças" }, "repositório mudou") : null,
    h("span", { class: "selo cor-orange" }, count ? `${count} ${count === 1 ? "alteração" : "alterações"} no rascunho` : "Modo Editar"),
    draftExitButton({ id: "descartar" }, count),
    h("button", { id: "salvar", class: "botao primario", type: "button", disabled: !count || !!app.salvando, onclick: saveDraft }, icon("salvar"), app.salvando ? "Salvando…" : "Salvar"),
  ] : ["anotacoes", "agentes", "documentos", "mapa", "testes"].includes(currentView()) ? [] : [h("button", { class: "botao", type: "button", onclick: startEditing }, icon("editar"), "Editar")];
  bar.replaceChildren(...items.filter(Boolean));
}

// Durante a gravação o card não recebe texto: ele não iria junto e se perderia.
function lockCard() {
  const body = document.querySelector("#painel .painel-colunas");
  if (!body) return;
  if (app.salvando && body.contains(document.activeElement)) document.activeElement.blur();  // o navegador só tiraria o foco depois
  body.inert = !!app.salvando;
}

// A falha ao salvar aparece no próprio card, que continua aberto com o texto.
function saveFailed(...children) {
  const body = app.folha?.startsWith("card:") && sheetOpen() && document.querySelector("#painel .painel-colunas");
  if (!body) return showPanel(...children);
  const notice = h("div", { class: "card-falha", role: "alert" }, children);
  document.querySelector("#painel .card-falha")?.remove();
  body.before(notice);
  notice.scrollIntoView({ block: "nearest" });
  app.formulario?.sync();
  if (app.pendente) readOpenForm();  // o que chegou durante a gravação
}

async function discardDraft() {
  if (app.salvando) return false;
  if ((draftCount() || unapplied()) && !window.confirm("Descartar as alterações não salvas?")) return false;
  app.rascunho = emptyDraft();
  app.anexosRascunho = {};
  persistDraft();
  app.editando = false;
  app.pendente = false;
  await refresh();
  await reloadCard();
  return true;
}

async function saveDraft() {
  if (app.salvando || !draftCount() || !leaveCard()) return;
  app.salvando = true;
  document.querySelector("#painel .card-falha")?.remove();
  renderToolbar();
  announce("Salvando alterações…");
  const d = app.rascunho;
  const body = {
    colunas: Object.entries(d.colunas).map(([id, nome]) => ({ id, nome })),
    complementos: d.complementos,
    correcoes: d.correcoes || [],
  };
  let response, result;
  try {
    body.tarefas = await draftChanges(d, app.anexosRascunho);
    const payload = JSON.stringify(body);
    if (new TextEncoder().encode(payload).length > 2000000) {
      app.salvando = false;
      renderToolbar();
      return saveFailed(h("p", { class: "aviso erro" }, "O rascunho passa de 2 MB. Remova anexos do rascunho e salve em etapas."));
    }
    response = await sendWrite("/api/salvar", { method: "POST", headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN }, body: payload });
    result = await response.json();
  } catch (error) {
    app.salvando = false;
    renderToolbar();
    announce("Falha ao salvar. O rascunho continua guardado.");
    return saveFailed(h("p", { class: "aviso erro" }, "Servidor indisponível; o rascunho continua guardado. " + error.message));
  }
  // Gravou, ou o card mudou em outro lugar: os campos seguem bloqueados até a tela ser relida.
  const reread = async () => {
    try { await refresh(); } finally { app.salvando = false; renderToolbar(); }
  };
  if (response.ok) {
    app.rascunho = emptyDraft();
    app.anexosRascunho = {};
    persistDraft();
    app.editando = false;
    app.pendente = false;
    await reread();
    announce("Alterações salvas.");
    return showPanel(
      h("h2", {}, "Salvo"),
      result.aviso ? h("p", { class: "aviso erro" }, result.aviso) : null,
      h("pre", { class: "registro" }, result.resumo),
      h("button", { class: "botao primario", type: "button", onclick: (e) => copy(result.resumo, e.currentTarget) }, icon("copiar"), "Copiar resumo"));
  }
  if (response.status === 409) {
    announce("Conflito ao salvar. Revise as tarefas alteradas em outro lugar.");
    const lost = (result.conflitos || []).map((id) => [id, d.tarefas[id]]);
    const materials = lost.some(([id, e]) => e?.anotacoes?.length || e?.campos?.links !== undefined || e?.arquivar || app.anexosRascunho[id]);
    if (materials) {
      app.pendente = false;
      await reread();
      return showPanel(h("h2", {}, "Tarefa alterada em outro lugar"),
        h("p", { class: "aviso erro" }, result.error),
        h("p", {}, "O rascunho foi mantido. Confira as alterações no card antes de descartar e refazer sobre a versão atual."));
    }
    for (const [id] of lost) delete d.tarefas[id];
    persistDraft();
    app.pendente = false;
    await reread();
    return showPanel(h("h2", {}, "Tarefas alteradas em outro lugar"),
      h("p", { class: "aviso erro" }, result.error),
      h("p", {}, "Nada foi gravado. A tela foi recarregada; refaça estas alterações sobre a versão atual:"),
      h("pre", { class: "registro" }, lost.map(([id, e]) => `${id}: ${JSON.stringify(e && e.campos)}${e && e.registro ? " + registro: " + e.registro : ""}`).join("\n")));
  }
  app.salvando = false;
  renderToolbar();
  if (response.status === 422) {
    announce("Nada foi gravado. Revise o termo confidencial indicado.");
    return saveFailed(h("h2", {}, "Termo confidencial"),
      h("p", { class: "aviso erro" }, result.error + ". Nada foi gravado."),
      h("ul", { class: "perguntas" }, (result.termos || []).map((hit) => h("li", {},
        h("strong", {}, `${hit.id} · ${hit.campo}: `), hit.termos.join(", "), h("div", { class: "passo" }, hit.texto),
        result.base_confidencial && !["titulo", "coluna", "links", "arquivar"].includes(hit.campo)
          ? h("button", { class: "botao", type: "button", onclick: () => moveToComplement(hit) }, "Mover para o complemento confidencial")
          : h("div", { class: "passo" }, "Reescreva este texto sem o termo.")))));
  }
  return saveFailed(h("p", { class: "aviso erro" }, result.error || "Falha ao salvar"));
}

function moveToComplement(hit) {
  if (!leaveCard()) return;
  const entry = app.rascunho.tarefas[hit.id];
  if (entry) {
    if (hit.campo === "registro") delete entry.registro;
    else entry.campos[hit.campo] = null;
  }
  app.rascunho.complementos.push({ id: hit.id, texto: `${hit.campo}: ${hit.texto}` });
  persistDraft();
  closePanel();
  render();
}

function showPanel(...children) {
  const panel = document.getElementById("painel");
  beginPanel();
  panel.setAttribute("aria-busy", "false");
  const [first, ...rest] = children.flat(Infinity).filter(Boolean);
  const title = first && first.tagName === "H2" ? first.textContent : "YABook Tasks";
  fill(panel,
    panelHeader(title),
    h("div", { class: "painel-corpo" }, first && first.tagName === "H2" ? rest : [first, ...rest]));
  focusPanel();
}
