'use strict';
// Leitura das sessões de diff gravadas pelo hook do YABook (diff_runtime). Sem dependência do VS Code.
const fs = require('fs');
const os = require('os');
const path = require('path');

const OUTSIDE = '_externos/';

function defaultBase(setting, env = process.env) {
  if (setting) return expand(setting);
  if (env.YABOOK_DIFFS) return expand(env.YABOOK_DIFFS);
  const config = env.YABOOK_CONFIG ? expand(env.YABOOK_CONFIG) : path.join(os.homedir(), '.config', 'yabook', 'config.json');
  return path.join(path.dirname(config), 'diffs');
}

function expand(value) {
  return value.startsWith('~') ? path.join(os.homedir(), value.slice(1)) : value;
}

function readManifest(file) {
  try {
    const data = JSON.parse(fs.readFileSync(file, 'utf8'));
    return data && Array.isArray(data.arquivos) ? Object.assign(data, { manifesto: file, pasta: path.dirname(file) }) : null;
  } catch (error) {
    return null;
  }
}

// Todas as sessões, da atualizada mais recentemente para a mais antiga.
function listSessions(base) {
  const found = [];
  for (const project of safeDir(base)) {
    for (const session of safeDir(path.join(base, project))) {
      const data = readManifest(path.join(base, project, session, 'manifest.json'));
      if (data) found.push(data);
    }
  }
  return found.sort((a, b) => String(b.atualizada).localeCompare(String(a.atualizada)));
}

function safeDir(folder) {
  try {
    return fs.readdirSync(folder, { withFileTypes: true }).filter((e) => e.isDirectory()).map((e) => e.name);
  } catch (error) {
    return [];
  }
}

function within(child, parent) {
  const rel = path.relative(parent, child);
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
}

// Sessão pertence ao workspace quando o projeto contém a pasta aberta ou está dentro dela.
function forWorkspace(sessions, folders) {
  if (!folders.length) return sessions;
  return sessions.filter((s) => folders.some((f) => within(f, s.projeto) || within(s.projeto, f)));
}

// Espelha diff_runtime/store.py:target. Fora do projeto: unidade do Windows, rede ou raiz do sistema.
function target(session, rel) {
  if (!rel.startsWith(OUTSIDE)) return path.join(session.projeto, rel);
  const rest = rel.slice(OUTSIDE.length);
  return /^([A-Za-z]:)?\//.test(rest) ? rest : '/' + rest;
}

function read(file) {
  try {
    return fs.readFileSync(file);
  } catch (error) {
    return null;
  }
}

// Visão: 'sessao' (tudo), 'ultima' ou número da rodada. Espelha diff_runtime/store.py:view_items.
// Sem rodadas (sessão antiga), cai na sessão inteira. Rodada antiga termina onde a seguinte começou.
function viewItems(session, view = 'sessao') {
  const rounds = session.rodadas || [];
  if (view === 'sessao' || !rounds.length) return { key: 'sessao', items: session.arquivos };
  const chosen = view === 'ultima' || view === undefined ? rounds[rounds.length - 1] : rounds.find((r) => String(r.numero) === String(view));
  if (!chosen) return { key: `rodada-${view}`, items: [] };
  const later = rounds.slice(rounds.indexOf(chosen) + 1);
  const items = chosen.arquivos.map((item) => {
    const following = later.flatMap((r) => r.arquivos).find((i) => i.caminho === item.caminho);
    return following ? Object.assign({}, item, { depois: following.antes }) : item;
  });
  return { key: `rodada-${chosen.numero}`, items };
}

// Chave de visão ('sessao' ou 'rodada-N') para o argumento de viewItems.
function viewArg(key) {
  const match = /^rodada-(\d+)$/.exec(key || '');
  return match ? Number(match[1]) : key === 'sessao' ? 'sessao' : 'ultima';
}

// Arquivos alterados: antes (cópia guardada ou null se novo) e depois (atual ou null se removido).
function changes(session, view = 'sessao') {
  const result = [];
  for (const item of viewItems(session, view).items) {
    const before = item.antes ? path.join(session.pasta, item.antes) : null;
    const after = 'depois' in item ? (item.depois ? path.join(session.pasta, item.depois) : path.join(session.pasta, '_ausente'))
      : target(session, item.caminho);
    const old = before ? read(before) : null;
    const now = read(after);
    if (old === null && now === null) continue;
    if (old !== null && now !== null && old.equals(now)) continue;
    const estado = old === null ? 'novo' : now === null ? 'removido' : 'alterado';
    result.push({ caminho: item.caminho, estado, antes: old === null ? null : before, depois: now === null ? null : after });
  }
  return result;
}

// Data e hora da última atualização, no formato "dd/mm hh:mm".
function dateTime(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(String(value || ''));
  return match ? `${match[3]}/${match[2]} ${match[4]}` : '';
}

function when(session) {
  return dateTime(session.atualizada);
}

function roundDescription(round) {
  return [dateTime(round.inicio), (round.pedido || '').trim()].filter(Boolean).join(' · ');
}

// Nome do chat (espelha diff_runtime/store.py:session_title); sem ele, a primeira mensagem com edição.
function title(session) {
  const rounds = session.rodadas || [];
  return session.titulo || (rounds.length ? rounds[0].pedido : '') || '';
}

// Rótulo da sessão: o nome do chat; sessões antigas sem nome ficam com projeto e data.
function label(session) {
  return title(session) || `${path.basename(session.projeto)} · ${when(session)}`;
}

module.exports = { defaultBase, listSessions, forWorkspace, changes, viewItems, viewArg, label, title, when, roundDescription, readManifest, target };
