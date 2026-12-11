'use strict';
// Estado de revisão das alterações do agente: por sessão e rodada, invalidado quando a rodada muda.
const crypto = require('crypto');

// Impressão digital do conteúdo da rodada (arquivos e cópias guardadas): se mudar, volta a ficar pendente.
function fingerprint(round) {
  const files = (round.arquivos || []).map((item) => [item.caminho, item.antes || '', item.depois || '']);
  return crypto.createHash('sha1').update(JSON.stringify(files)).digest('hex').slice(0, 12);
}

// Unidades revisáveis da sessão: cada rodada com arquivos; sessão antiga sem rodadas conta como uma só.
function units(session) {
  const rounds = (session.rodadas || []).filter((round) => (round.arquivos || []).length);
  if (rounds.length) return rounds.map((round) => ({ key: String(round.numero), print: fingerprint(round) }));
  return (session.arquivos || []).length ? [{ key: 'sessao', print: fingerprint({ arquivos: session.arquivos }) }] : [];
}

function reviewed(state, session, unit) {
  return ((state || {})[session.pasta] || {})[unit.key] === unit.print;
}

function pending(state, session) {
  return units(session).filter((unit) => !reviewed(state, session, unit));
}

function count(state, sessions) {
  return sessions.reduce((total, session) => total + pending(state, session).length, 0);
}

// `view`: 'sessao' (todas as rodadas), número da rodada ou omitido (a sessão toda). Devolve novo estado.
function mark(state, session, view) {
  const wanted = view === undefined || view === 'sessao' ? units(session) : units(session).filter((unit) => unit.key === String(view));
  const next = Object.assign({}, state);
  next[session.pasta] = Object.assign({}, next[session.pasta]);
  for (const unit of wanted) next[session.pasta][unit.key] = unit.print;
  return next;
}

function markAll(state, sessions) {
  return sessions.reduce((current, session) => mark(current, session), state || {});
}

// Estado de uma visão da árvore: rodada, ou sessão inteira (revisada só quando todas as rodadas estão).
function viewReviewed(state, session, view) {
  const all = units(session);
  const chosen = view === 'sessao' || view === undefined ? all : all.filter((unit) => unit.key === String(view));
  return chosen.length > 0 && chosen.every((unit) => reviewed(state, session, unit));
}

module.exports = { fingerprint, units, pending, count, mark, markAll, viewReviewed };
