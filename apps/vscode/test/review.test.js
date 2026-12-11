'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const review = require('../lib/review');

const session = (rounds) => ({ pasta: '/diffs/p/s1', arquivos: [{ caminho: 'a.js' }], rodadas: rounds });
const round = (numero, ...paths) => ({ numero, arquivos: paths.map((caminho) => ({ caminho, antes: `${caminho}.0`, depois: null })) });

test('conta rodadas não revisadas e some ao marcar', () => {
  const s = session([round(1, 'a.js'), round(2, 'b.js')]);
  assert.equal(review.count({}, [s]), 2);
  const state = review.mark({}, s, 1);
  assert.equal(review.count(state, [s]), 1);
  assert.equal(review.viewReviewed(state, s, 1), true);
  assert.equal(review.viewReviewed(state, s, 'sessao'), false);
  assert.equal(review.count(review.markAll(state, [s]), [s]), 0);
});

test('mudança na rodada volta a ficar pendente', () => {
  const state = review.mark({}, session([round(1, 'a.js')]), 1);
  assert.equal(review.count(state, [session([round(1, 'a.js')])]), 0);
  assert.equal(review.count(state, [session([round(1, 'a.js', 'novo.js')])]), 1);
});

test('estado persiste como JSON puro e sessão antiga sem rodadas conta como uma', () => {
  const old = { pasta: '/diffs/p/velha', arquivos: [{ caminho: 'x' }], rodadas: [] };
  assert.equal(review.count({}, [old]), 1);
  const state = JSON.parse(JSON.stringify(review.mark({}, old)));
  assert.equal(review.count(state, [old]), 0);
  assert.equal(review.count({}, [{ pasta: '/v', arquivos: [], rodadas: [] }]), 0);
});

test('marcar a sessão inteira revisa todas as rodadas', () => {
  const s = session([round(1, 'a.js'), round(2, 'b.js')]);
  assert.equal(review.count(review.mark({}, s, 'sessao'), [s]), 0);
});
