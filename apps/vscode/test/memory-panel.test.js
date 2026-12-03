'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { memoryHtml } = require('../lib/memory-panel');

test('apresenta conteúdo, detalhes e origem sem inserir HTML do registro', () => {
  const output = memoryHtml('Memória', { title: '<b>Registro</b>', content: 'Uma regra\nOutra linha',
    application: 'Aplicar ao revisar', state: 'confirmed' }, [{ id: 'task-a', numero: 180, titulo: 'Revisar' }], 'teste');
  assert.match(output, /<h1>&lt;b&gt;Registro&lt;\/b&gt;<\/h1>/);
  assert.match(output, /<h2>Conteúdo<\/h2><p>Uma regra\nOutra linha<\/p>/);
  assert.match(output, /Tarefas de origem/);
  assert.match(output, /data-task="0">@180 · Revisar/);
  assert.match(output, /<summary>Detalhes do registro<\/summary>/);
  assert.doesNotMatch(output, /<b>Registro<\/b>/);
});

test('apresenta histórico vazio e estado local como leitura estruturada', () => {
  assert.match(memoryHtml('Histórico', []), /Nenhum registro/);
  assert.match(memoryHtml('Estado local', { modificacoesLocais: 0 }), /<dt>Alterações locais<\/dt><dd><p>0<\/p>/);
});
