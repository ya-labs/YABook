// Os casos do mod `hooks/troca.ts` com um Claude Code de mentira. Quem roda é `test_troca.py`.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'

let vez = 0
async function abrir(ambiente = { HOME: '/h' }, muda = {}) {
  const { register } = await import(`./troca.mjs?${vez++}`) // o estado do mod é do arquivo: cada caso usa um novo
  const m = { ambiente, hooks: {}, relogios: [], agora: 1e6, conversa: 'antiga', mudou: 1, rascunho: '', limpou: 0, etapa: false, passos: [], enviados: [], visto: '', noPasso: {}, resposta: {}, turnos: 0, sinais: [], gravacao: 'x', pasta: '/', ...muda }
  const $ = {
    plugin: { root: '/p' },
    env: { get: async n => ambiente[n], set: async (n, v) => { ambiente[n] = v; return {} } },
    fs: { exists: async c => { m.visto ||= c; return c.endsWith('.etapa') ? m.etapa : true }, stat: async () => ({ mtimeMs: m.mudou }), write: async c => void m.sinais.push(c), remove: async c => void m.sinais.push(`-${c}`) },
    clock: { now: async () => m.agora, every: (ms, f) => { const r = { ms, f }; m.relogios.push(r); return { cancel() { m.relogios.splice(m.relogios.indexOf(r), 1) } } }, after: (ms, f) => void f() },
    session: { id: async () => m.conversa, turns: async () => m.turnos, info: async () => ({ transcriptPath: m.gravacao }), cwd: async () => m.pasta, usage: async () => ({ context: { tokens: 1 } }) },
    agent: { list: async () => [] },
    prompt: { read: async () => ({ text: m.rascunho }), submit: async e => { m.enviados.push(e.text); return {} } },
    ui: { log() {}, status() {} },
    command: { run: async () => { m.limpou++; await m.noClear?.(); m.conversa = 'nova'; return {} } },
    process: {
      run: async (argv, { stdin }) => {
        const nome = argv[3], dados = JSON.parse(stdin)
        m.passos.push([nome, dados])
        await m.noPasso[nome]?.()
        if (m.real) return { exitCode: 0, stdout: m.real(['passo', nome], stdin), stderr: '' }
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
{ // a variável do bilhete só existe durante a limpeza: um `claude -p` aberto em qualquer outra hora não a herda
  const m = await abrir()
  m.noPasso.liberar = () => { throw new Error('trava ocupada') }
  await m.olhar()
  assert.deepEqual([m.limpou, m.ambiente.YABOOK_TROCA], [0, undefined])
  m.noPasso = { cancelar: () => { m.noCancelar = m.ambiente.YABOOK_TROCA } }
  m.noClear = () => { m.durante = m.ambiente.YABOOK_TROCA; throw new Error('recusada') }
  await m.olhar()
  assert.deepEqual([m.durante, m.nomes().at(-1), m.noCancelar, m.ambiente.YABOOK_TROCA], ['p1', 'cancelar', undefined, undefined])
}
{ // mensagem que passou à frente da limpeza: o turno dela, na conversa de sempre, já não tem a variável
  const m = await abrir()
  m.noClear = async () => {
    await m.evento('prompt.submit'); await m.evento('turn.start', { text: 'oi' })
    m.noTurno = [m.conversa, m.ambiente.YABOOK_TROCA]
    assert.ok((await m.evento('session.load')).skip)
    throw new Error('parou na porta')
  }
  await m.olhar()
  assert.deepEqual([m.noTurno, m.dados('cancelar').de_novo, m.ambiente.YABOOK_TROCA], [['antiga', undefined], true, undefined])
}
{ // a pessoa limpou um chat desligado de propósito, com a função ligada em outro lugar: a chave vai junto
  const m = await abrir()
  m.resposta.situacao = { ligado: false }; m.mudou = 2
  m.relogios.find(r => r.ms === 60000).f(); await m.espera()
  m.conversa = 'nova'
  await m.evento('session.end', { reason: 'clear', sessionId: 'antiga' }); await m.espera()
  assert.deepEqual([m.dados('seguir')?.antiga, m.dados('seguir')?.conversa], ['antiga', 'nova'])
}
{ // com o programa de verdade: conversa reaberta, `trocar` na caixa e `acordar` atrás dele
  const { python, programa, gravacao, pasta } = JSON.parse(process.env.TROCA_REAL)
  const real = (args, input = '') => {
    const feito = spawnSync(python, [programa, ...args], { input, encoding: 'utf8', env: { ...process.env, PYTHONUTF8: '1' } })
    assert.equal(feito.status, 0, feito.stderr)
    return feito.stdout
  }
  const m = await abrir(undefined, { real, turnos: 3, gravacao, pasta })
  const vezes = nome => m.nomes().filter(n => n === nome).length
  await m.olhar(); await m.olhar()
  assert.deepEqual([vezes('proximo'), m.enviados], [2, []]) // tenta de novo sem mensagem de ninguém, e sem abrir turno
  real(['pedir', 'acordar', '--para', 'antiga', '--texto', 'acorde'])
  await m.olhar()
  assert.equal(m.enviados.length, 1)
  assert.match(m.enviados[0], /acorde/)
  await m.olhar()
  assert.equal(m.enviados.length, 1) // enviado e ainda sem turno: não repete
  await m.evento('turn.start', { text: m.enviados[0] })
  while (!vezes('comecou')) await m.espera()
  await m.espera()
  await m.evento('classic.Stop', { background_tasks: [], session_crons: [] }); await m.evento('turn.complete')
  await m.olhar()
  assert.deepEqual([m.limpou, m.enviados.length, vezes('retomar')], [1, 2, 1])
  assert.match(m.enviados[1], /bilhete/)
}
{ // a mesma pasta que o Python usa
  assert.equal((await abrir({ HOME: '/c/Users/a', USERPROFILE: 'C:/Users/a' })).visto, 'C:/Users/a/.config/yabook/troca/ligado.json')
  assert.equal((await abrir()).visto, '/h/.config/yabook/troca/ligado.json')
}
// Passam os minutos; `vezes` conta as conferências de cada gatilho.
const parou = async m => { await m.evento('classic.Stop', { background_tasks: [], session_crons: [] }); await m.evento('turn.complete'); await m.espera() }
const minuto = async (m, n) => { m.agora += n * 60_000; m.relogios.find(r => r.ms === 60_000).f(); await m.espera() }
const vezes = (m, motivo) => m.passos.filter(p => p[0] === 'gatilho' && p[1].motivo === motivo).length
{ // 50 minutos parado confere o tamanho uma vez; depois de 60, nada
  const m = await abrir()
  await parou(m)
  await minuto(m, 49); assert.equal(vezes(m, 'frio'), 0)
  await minuto(m, 2); await minuto(m, 1); assert.equal(vezes(m, 'frio'), 1)
  await m.evento('prompt.submit', { text: 'x' }); await parou(m)
  await minuto(m, 61); assert.equal(vezes(m, 'frio'), 1)
  assert.equal(vezes(m, 'etapa'), 0)
  m.etapa = true; await parou(m); assert.equal(vezes(m, 'etapa'), 1) // a marca do commit ou do PR
}
{ // uma noite de 12 horas com a troca recusada sempre: o turno que o gatilho abre não arma outro; mensagem de alguém arma
  const m = await abrir()
  m.resposta.proximo = { acao: 'nada' }
  const noite = async minutos => {
    for (let i = 0; i < minutos; i++) {
      const antes = vezes(m, 'frio')
      await minuto(m, 1)
      if (vezes(m, 'frio') === antes) continue
      const text = 'The yabook plugin sent a message:\n<yabook-pedido id="x">\nescreva o bilhete\n</yabook-pedido>'
      await m.evento('prompt.submit', { text, origin: { kind: 'plugin', name: 'yabook' } }); await m.evento('turn.start', { text }); await parou(m)
    }
  }
  await m.evento('prompt.submit', { text: 'oi', origin: { kind: 'human' } }); await parou(m)
  await noite(12 * 60); assert.equal(vezes(m, 'frio'), 1)
  await m.evento('prompt.submit', { text: 'bom dia', origin: { kind: 'human' } }); await parou(m)
  await noite(60); assert.equal(vezes(m, 'frio'), 2)
}
{ // a cada minuto, só ligada, diz que o chat está aberto; ao fechar, tira o sinal
  const m = await abrir()
  await minuto(m, 1); await minuto(m, 1); assert.deepEqual(m.sinais, ['s.vivo', 's.vivo'])
  await m.evento('session.end', { reason: 'other' }); assert.equal(m.sinais.pop(), '-s.vivo')
  m.resposta.situacao = { ligado: false }; m.mudou = 2
  await minuto(m, 1); await m.evento('session.end', { reason: 'other' }); assert.equal(m.sinais.length, 2)
}
{ // ligada depois da última resposta, e a pessoa saiu do chat: a pausa também conta
  const m = await abrir()
  m.resposta.situacao = { ligado: false }; m.mudou = 2
  await minuto(m, 1); await m.evento('prompt.submit', { text: 'oi' }); await parou(m)
  m.resposta.situacao = { ligado: true, sinal: 's' }; m.mudou = 3
  await minuto(m, 1); assert.equal(vezes(m, 'frio'), 0)
  await minuto(m, 50); assert.equal(vezes(m, 'frio'), 1)
}
process.exit(0)
