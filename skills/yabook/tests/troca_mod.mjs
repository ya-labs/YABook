// Os casos do mod `hooks/troca.ts` com um Claude Code de mentira. Quem roda é `test_troca.py`.
import assert from 'node:assert/strict'

let vez = 0
async function abrir(ambiente = { HOME: '/h' }) {
  const { register } = await import(`./troca.mjs?${vez++}`) // o estado do mod é do arquivo: cada caso usa um novo
  const m = { hooks: {}, relogios: [], agora: 1e6, conversa: 'antiga', mudou: 1, rascunho: '', limpou: 0, passos: [], enviados: [], visto: '', noPasso: {}, resposta: {} }
  const $ = {
    plugin: { root: '/p' },
    env: { get: async n => ambiente[n], set: async () => ({}) },
    fs: { exists: async c => { m.visto ||= c; return true }, stat: async () => ({ mtimeMs: m.mudou }) },
    clock: { now: async () => m.agora, every: (ms, f) => { const r = { ms, f }; m.relogios.push(r); return { cancel() { m.relogios.splice(m.relogios.indexOf(r), 1) } } }, after() {} },
    session: { id: async () => m.conversa, turns: async () => 0, info: async () => ({ transcriptPath: 'x' }), cwd: async () => '/', usage: async () => ({ context: { tokens: 1 } }) },
    agent: { list: async () => [] },
    prompt: { read: async () => ({ text: m.rascunho }), submit: async e => { m.enviados.push(e.text); return {} } },
    ui: { log() {}, status() {} },
    command: { run: async () => { m.limpou++; await m.noClear?.(); m.conversa = 'nova'; return {} } },
    process: {
      run: async (argv, { stdin }) => {
        const nome = argv[3], dados = JSON.parse(stdin)
        m.passos.push([nome, dados])
        await m.noPasso[nome]?.()
        const padrao = { situacao: { ligado: true, sinal: 's' }, proximo: { acao: 'limpar', id: 'p1' }, liberar: { acao: 'limpar' }, retomar: { acao: 'enviar', id: 'p1', texto: 'p1 bilhete' } }
        return { exitCode: 0, stdout: JSON.stringify(m.resposta[nome] ?? padrao[nome] ?? { acao: 'nada' }), stderr: '' }
      },
    },
  }
  register((nome, hook) => { m.hooks[nome] = hook; return { catch() {} } })
  m.evento = (nome, e = {}) => m.hooks[nome]($, e, async x => x)
  m.espera = () => new Promise(r => setTimeout(r, 15))
  m.olhar = async () => { m.agora += 1e5; m.relogios.find(r => r.ms === 3000)?.f(); await m.espera() }
  m.nomes = () => m.passos.map(p => p[0])
  m.dados = nome => m.passos.filter(p => p[0] === nome).at(-1)?.[1]
  await m.evento('session.start'); await m.espera()
  return m
}

{ // caminho certo: consulta a chave por último, limpa, retoma, e só o turno dá baixa
  const m = await abrir()
  await m.olhar()
  assert.deepEqual([m.limpou, m.enviados, m.nomes().slice(-3)], [1, ['p1 bilhete'], ['proximo', 'liberar', 'retomar']])
  await m.evento('turn.start', { text: 'p1 bilhete' }); await m.espera()
  assert.equal(m.nomes().at(-1), 'comecou')
}
{ // turno que acaba por erro não passa pelo Stop: não dá para saber o que ficou rodando
  const m = await abrir()
  await m.evento('classic.Stop', { background_tasks: [], session_crons: [] })
  await m.evento('turn.start', { text: 'x', agentId: 'ajudante' })
  await m.olhar()
  assert.deepEqual([m.dados('proximo').rodando, m.dados('proximo').agendadas], [[], []])
  await m.evento('turn.start', { text: 'x' }); await m.evento('turn.complete')
  await m.olhar()
  assert.deepEqual([m.dados('proximo').rodando, m.dados('proximo').agendadas], [undefined, undefined])
}
{ // começou a escrever, ou desligou, durante a conferência
  const m = await abrir()
  m.noPasso.proximo = () => { m.rascunho = 'a pessoa começou a escrever' }
  await m.olhar()
  assert.deepEqual([m.limpou, m.dados('cancelar').de_novo], [0, true])
  m.rascunho = ''; m.noPasso = {}; m.resposta.liberar = { acao: 'avisar', motivo: 'desligada' }
  await m.evento('prompt.submit'); await m.olhar()
  assert.equal(m.limpou, 0)
}
{ // recado guardado durante a limpeza: o pedido volta à caixa, e o turno da retomada sai depois
  const m = await abrir()
  m.noClear = () => m.evento('prompt.submit')
  await m.olhar()
  assert.deepEqual([m.limpou, m.enviados, m.nomes().at(-1)], [1, [], 'cancelar'])
  m.resposta.situacao = { ligado: false } // desligar aqui não perde a retomada
  m.mudou = 2
  m.relogios.find(r => r.ms === 60000).f(); await m.espera()
  m.resposta.proximo = { acao: 'enviar', id: 'p1', texto: 'p1 bilhete' }
  await m.olhar()
  assert.deepEqual(m.enviados, ['p1 bilhete'])
}
{ // a mesma pasta que o Python usa
  assert.equal((await abrir({ HOME: '/c/Users/a', USERPROFILE: 'C:/Users/a' })).visto, 'C:/Users/a/.config/yabook/troca/ligado.json')
  assert.equal((await abrir()).visto, '/h/.config/yabook/troca/ligado.json')
}
{ // a fila: 50 minutos parado confere o tamanho uma vez; depois de 60, nada; resposta cortada vai no sinal de vida
  const m = await abrir()
  const minuto = async n => { m.agora += n * 60_000; m.relogios.find(r => r.ms === 60_000).f(); await m.espera() }
  await m.evento('classic.Stop', { background_tasks: [], session_crons: [] }); await m.evento('turn.complete'); await m.espera()
  m.passos.length = 0
  await minuto(49); assert.equal(m.dados('gatilho'), undefined)
  assert.deepEqual([m.dados('rotina').cortado, m.dados('rotina').livre > 0], [false, true])
  await minuto(2); await minuto(1)
  assert.deepEqual(m.passos.filter(p => p[0] === 'gatilho').map(p => p[1].motivo), ['frio'])
  await m.evento('prompt.submit'); await m.evento('turn.start', { text: 'x' }); await m.evento('turn.complete'); await m.espera()
  m.passos.length = 0
  await minuto(61)
  assert.deepEqual([m.dados('gatilho'), m.dados('rotina').cortado], [undefined, true])
}
process.exit(0)
