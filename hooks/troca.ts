import type { EngineInterface, Register } from 'claude-code'

// Troca de conversa (#1327). Este arquivo só decide a hora: vê o pedido, chama a limpeza e envia a mensagem de retomada.
// As regras, os arquivos e o bilhete são de `skills/yabook/scripts/troca.py`.
//
// Desligado, o custo é conferir uma vez por minuto se `ligado.json` existe. Falha daqui nunca muda a conversa.

const VIGIA = 60_000 // confere se a função foi ligada em algum chat
const PEDIDO = 3_000 // confere se há pedido para este chat, com ele ligado
const SILENCIO = 3_000 // sem mensagem nem resposta por este tempo antes de conferir

type Resposta = Record<string, any>

let marca = '' // caminho do ligado.json; vazio onde não há conversa que fique aberta
let versao: number | undefined // a do ligado.json que já foi lida
let pedido = '' // caminho do pedido deste chat; vazio com a função desligada nele
let vista = '' // a conversa que já se apresentou
let vigiando = false
let estado = 'idle'
let mexeu = 0 // última mensagem ou resposta
let mensagens = 0 // as que chegaram ao chat, de qualquer origem menos deste mod
let rodando: readonly unknown[] | undefined // undefined: não dá para saber
let agendadas: readonly unknown[] | undefined
let resposta = ''
let parou = false // Stop da pessoa: o Claude Code recusa a limpeza até chegar mensagem
let trocando = false
let marcaDeMensagens = -1 // com a limpeza pedida, quantas mensagens havia na conferência
let chegou = false // a limpeza foi cancelada porque chegou mensagem
let avisouStop = false
let relogio: { cancel: () => void } | undefined // o do pedido, só com a função ligada neste chat
let medir = false // a próxima resposta é a primeira da conversa nova

async function passo($: EngineInterface, nome: string, dados: Resposta): Promise<Resposta> {
  const endereco = await $.env.get('CLAUDE_CODE_HOST_SESSION_ID')
  const feito = await $.process.run(['python3', `${$.plugin.root}/skills/yabook/scripts/troca.py`, 'passo', nome], {
    stdin: JSON.stringify({ ...dados, endereco }), timeoutMs: 120_000,
  })
  if (feito.exitCode !== 0) throw new Error(`o passo ${nome} falhou: ${feito.stderr.trim().split('\n').pop()}`)
  return JSON.parse(feito.stdout)
}

function avisar($: EngineInterface, texto: string) {
  $.ui.log(`YABook: ${texto}`)
}

// Lê a chave de novo quando ela mudou ou quando a conversa é outra.
function escutar($: EngineInterface, caminho: string) {
  pedido = caminho
  if (caminho && !relogio) relogio = $.clock.every(PEDIDO, () => void olhar($))
  if (!caminho && relogio) {
    relogio.cancel()
    relogio = undefined
  }
}

async function vigiar($: EngineInterface) {
  if (!marca || trocando || vigiando) return
  vigiando = true
  try {
    const agora = (await $.fs.exists(marca)) ? (await $.fs.stat(marca)).mtimeMs : undefined
    if (agora === undefined) {
      versao = undefined
      escutar($, '')
      return
    }
    const conversa = await $.session.id()
    if (agora === versao && conversa === vista) return
    const dito = await passo($, 'situacao', { conversa })
    escutar($, dito.ligado ? dito.pedido : '')
    versao = agora
    vista = conversa
  } catch (erro) {
    $.ui.log(`YABook: troca de conversa sem ler a chave: ${erro}`, { to: 'debug' })
  } finally {
    vigiando = false
  }
}

async function olhar($: EngineInterface) {
  if (!pedido || trocando || (parou && avisouStop) || estado !== 'idle') return
  if ((await $.clock.now()) - mexeu < SILENCIO) return
  try {
    if (!(await $.fs.exists(pedido))) return
  } catch {
    return
  }
  if (trocando || estado !== 'idle') return
  trocando = true
  try {
    if (parou) {
      avisouStop = true
      const motivo = 'depois do Stop, só com uma mensagem nova'
      await passo($, 'adiar', { conversa: await $.session.id(), motivo })
      avisar($, `a troca de conversa espera: ${motivo}.`)
    } else {
      await trocar($)
    }
  } catch (erro) {
    avisar($, `a troca de conversa falhou: ${erro}`)
  } finally {
    trocando = false
    marcaDeMensagens = -1
    $.ui.status(undefined)
  }
}

async function trocar($: EngineInterface) {
  const antes = mensagens
  const antiga = await $.session.id()
  const ajudantes = (await $.agent.list()).filter(a => !['completed', 'failed', 'killed', 'idle'].includes(a.status)).length
  $.ui.status('YABook: conferindo para trocar de conversa')
  const dito = await passo($, 'conferir', {
    conversa: antiga, estado, rodando, agendadas, ajudantes, resposta,
    transcript: (await $.session.info()).transcriptPath, cwd: await $.session.cwd(), caixa: (await $.prompt.read()).text,
  })
  if (!dito.ok) {
    if (dito.motivo) avisar($, `${dito.espera ? 'a troca de conversa espera' : 'não troquei de conversa'}: ${dito.motivo}.`)
    return
  }
  const { tarefa } = dito
  let motivo = ''
  chegou = false
  marcaDeMensagens = antes
  await $.env.set('YABOOK_TROCA', tarefa)
  if (mensagens !== antes || parou || estado !== 'idle') {
    chegou = true
  } else {
    $.ui.status('YABook: trocando de conversa')
    try {
      const saida = await $.command.run({ command: 'clear' })
      motivo = `a limpeza foi recusada${saida?.text ? `: ${saida.text}` : ''}`
    } catch (erro) {
      motivo = `a limpeza foi recusada: ${erro}`
    }
  }
  const nova = await $.session.id()
  marcaDeMensagens = -1
  if (nova === antiga) {
    await $.env.set('YABOOK_TROCA', undefined)
    if (chegou) motivo = 'chegou mensagem no instante da troca'
    const volta = await passo($, 'cancelar', { tarefa, motivo, de_novo: chegou || parou })
    avisar($, `${volta.espera ? 'a troca de conversa espera' : 'não troquei de conversa'}: ${motivo}.`)
    return
  }
  medir = true
  rodando = agendadas = []
  resposta = ''
  try {
    const { texto } = await passo($, 'retomar', { tarefa, nova, chegou: mensagens !== antes })
    await $.env.set('YABOOK_TROCA', undefined)
    vista = nova
    if (texto) void $.prompt.submit({ text: texto }).catch(erro => avisar($, `a conversa foi trocada, mas a retomada não saiu: ${erro}. A próxima mensagem entrega o bilhete.`))
  } catch (erro) {
    // A variável fica: é por ela que o hook da próxima mensagem liga as conversas.
    avisar($, `a conversa foi trocada, mas a retomada falhou: ${erro}. A próxima mensagem entrega o bilhete.`)
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const saida = await next(e)
    try {
      const entrada = (await $.env.get('CLAUDE_CODE_ENTRYPOINT')) ?? ''
      if (entrada.startsWith('sdk')) return saida // `claude -p` e programas: a conversa acaba com a resposta
      const config = await $.env.get('YABOOK_CONFIG')
      const casa = (await $.env.get('HOME')) || (await $.env.get('USERPROFILE'))
      const pasta = config ? config.replace(/[\\/][^\\/]*$/, '') : `${casa}/.config/yabook`
      marca = `${pasta.replace(/^~(?=[\\/])/, casa ?? '~')}/troca/ligado.json`
      rodando = agendadas = (await $.session.turns()) === 0 ? [] : undefined
      $.clock.every(VIGIA, () => void vigiar($))
      void vigiar($)
    } catch (erro) {
      $.ui.log(`YABook: troca de conversa indisponível: ${erro}`, { to: 'debug' })
    }
    return saida
  })

  on('session.state', async ($, e, next) => {
    estado = e.status
    return next(e)
  })

  on('session.stop', async ($, e, next) => {
    parou = true
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    mensagens++
    parou = avisouStop = false
    if (pedido) mexeu = await $.clock.now()
    return next(e)
  })

  on('classic.Stop', async ($, e, next) => {
    rodando = e.background_tasks ?? []
    agendadas = e.session_crons ?? []
    resposta = e.last_assistant_message ?? ''
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    const saida = await next(e)
    if (e.agentId !== undefined || !marca) return saida
    if (pedido) mexeu = await $.clock.now()
    if (medir) {
      medir = false
      const conversa = await $.session.id()
      const { tokens } = (await $.session.usage()).context
      void passo($, 'nasceu', { conversa, tokens }).then(dito => dito.aviso && avisar($, `${dito.aviso}.`), () => undefined)
    }
    void vigiar($)
    return saida
  })

  // A última porta antes da limpeza. Mensagem que entrou depois da conferência é respondida na conversa de sempre, e a
  // limpeza, que ficou na fila atrás dela, para aqui.
  on('session.load', async ($, e, next) => {
    if (marcaDeMensagens >= 0 && (mensagens !== marcaDeMensagens || parou)) {
      chegou = true
      return { skip: 'YABook: chegou mensagem; a conversa fica como está' }
    }
    return next(e)
  }).catch(($, e, next) => (next.called || marcaDeMensagens < 0 ? next(e) : { skip: 'YABook: não deu para conferir' }))

  on('session.end', async ($, e, next) => {
    const saida = await next(e)
    // A própria pessoa limpou um chat ligado: ele continua ligado na conversa nova.
    if (e.reason === 'clear' && pedido && !trocando) {
      const antiga = e.sessionId
      $.clock.after(1_000, async () => {
        try {
          const conversa = await $.session.id()
          const dito = await passo($, 'seguir', { antiga, conversa })
          escutar($, dito.ligado ? dito.pedido : '')
          vista = conversa
        } catch (erro) {
          $.ui.log(`YABook: troca de conversa não seguiu a limpeza: ${erro}`, { to: 'debug' })
        }
      })
    }
    return saida
  })
}
