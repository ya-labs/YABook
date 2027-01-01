import type { EngineInterface, Register } from 'claude-code'

// Troca de conversa (#1327). Este arquivo só decide a hora: vê o pedido, chama a limpeza e envia a mensagem de retomada.
// As regras, os arquivos e o bilhete são de `skills/yabook/scripts/troca.py`.
//
// Desligado, o custo é conferir uma vez por minuto se `ligado.json` existe. Falha daqui nunca muda a conversa.

const VIGIA = 60_000 // confere se a função foi ligada em algum chat
const SINAL = 3_000 // confere se há pedido para este chat, com ele ligado
const SILENCIO = 3_000 // sem mensagem nem resposta por este tempo antes de conferir
const FRIO = 50 * 60_000 // parado este tempo, o chat grande troca antes de o cache vencer
const TARDE = 60 * 60_000 // passou disto (PC suspenso, por exemplo): não acorda ninguém; a próxima mensagem recomeça a conta
const RITMO = 5 // minutos entre duas rotinas da fila sem aviso pendente
const PAUSA = 60_000 // depois de um pedido que espera, até tentar de novo sem nada ter mudado no chat

type Resposta = Record<string, any>

let marca = '' // caminho do ligado.json; vazio onde não há conversa que fique aberta
let versao: number | undefined // a do ligado.json que já foi lida
let sinal = '' // caminho do sinal de pedido deste chat; vazio com a função desligada nele
let vista = '' // a conversa que já se apresentou
let vigiando = false
let estado = 'idle'
let esperando = 0 // desde quando um pedido de permissão ou pergunta espera a pessoa
let aberto = 0 // quando este processo abriu o chat
let mexeu = 0 // última mensagem ou resposta, com a função ligada ou não
let mensagens = 0 // as que chegaram ao chat, de qualquer origem menos deste mod
let rodando: readonly unknown[] | undefined // undefined: não dá para saber
let agendadas: readonly unknown[] | undefined
let resposta = ''
let parou = false // Stop da pessoa: o Claude Code recusa a limpeza até chegar mensagem
let trocando = false
let marcaDeMensagens = -1 // com a limpeza pedida, quantas mensagens havia na conferência
let limpando = '' // a conversa que está sendo limpa
let chegou = false // a limpeza foi cancelada porque chegou mensagem
let naoAntes = 0 // hora em que se pode olhar a caixa de novo; mensagem nova zera
let avisado = '' // último motivo mostrado; mensagem nova zera
let enviado = '' // pedido cuja mensagem foi enviada e cujo turno ainda não começou
let enviadoEm = 0
let relogio: { cancel: () => void } | undefined // o do pedido, só com a função ligada neste chat
let minutos = 0
let esfriou = -1 // quantas mensagens havia na última conferência da pausa: o turno que ela abre não a repete
let retomando = '' // já limpou, e a mensagem deste pedido ainda não abriu turno: desligar agora não a perde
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
  sinal = caminho
  if (caminho && !relogio) relogio = $.clock.every(SINAL, () => void olhar($))
  if (!caminho && relogio) {
    relogio.cancel()
    relogio = undefined
  }
}

async function vigiar($: EngineInterface) {
  if (!marca || trocando || retomando || vigiando) return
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
    escutar($, dito.ligado ? dito.sinal : '')
    versao = agora
    vista = conversa
  } catch (erro) {
    $.ui.log(`YABook: troca de conversa sem ler a chave: ${erro}`, { to: 'debug' })
  } finally {
    vigiando = false
  }
}

// A cada minuto, com a função ligada neste chat: a pausa longa e a fila da frente (`fila.py`).
async function ritmo($: EngineInterface) {
  if (!sinal || trocando) return
  try {
    const conversa = await $.session.id()
    const agora = await $.clock.now()
    const desde = mexeu || aberto // chat reaberto ainda não teve mensagem nem resposta
    const parado = estado === 'idle' ? agora - desde : 0
    if (mexeu && parado >= FRIO && parado < TARDE && esfriou !== mensagens && !parou) {
      esfriou = mensagens
      await gatilho($, conversa, 'frio')
    }
    const fila = marca.replace(/ligado\.json$/, 'fila/')
    if (!(await $.fs.exists(`${fila}ligada.json`))) return
    if (minutos++ % RITMO === 0 || (await $.fs.exists(`${fila}pendente`))) {
      // Sem o Stop da última resposta, ela foi cortada por erro ou limite, ou o chat foi reaberto: a troca espera uma resposta.
      await passo($, 'rotina', {
        conversa, parou, esperando, cortado: parado > 0 && rodando === undefined,
        livre: parado && !rodando?.length ? desde : 0, // desde quando está sem nada a fazer
      })
    }
  } catch (erro) {
    $.ui.log(`YABook: rotina da fila falhou: ${erro}`, { to: 'debug' })
  }
}

async function gatilho($: EngineInterface, conversa: string, motivo: string) {
  await passo($, 'gatilho', { ...(await fatos($)), conversa, motivo })
}

// O que só o Claude Code sabe e a conferência da troca precisa.
async function fatos($: EngineInterface): Promise<Resposta> {
  const ajudantes = (await $.agent.list()).filter(a => !['completed', 'failed', 'killed', 'idle'].includes(a.status)).length
  return {
    estado, parou, rodando, agendadas, ajudantes, resposta,
    transcript: (await $.session.info()).transcriptPath, cwd: await $.session.cwd(), caixa: (await $.prompt.read()).text,
  }
}

async function olhar($: EngineInterface) {
  if (!sinal || trocando || estado !== 'idle') return
  const agora = await $.clock.now()
  if (agora < naoAntes || agora - mexeu < SILENCIO || (enviado && agora - enviadoEm < PAUSA)) return
  try {
    if (!(await $.fs.exists(sinal))) return
  } catch {
    return
  }
  if (trocando || estado !== 'idle') return
  trocando = true
  try {
    await atender($)
  } catch (erro) {
    naoAntes = agora + PAUSA
    avisar($, `o pedido na caixa deste chat falhou e continua lá: ${erro}`)
  } finally {
    trocando = false
    marcaDeMensagens = -1
    limpando = ''
    $.ui.status(undefined)
  }
}

async function atender($: EngineInterface) {
  const antes = mensagens
  const conversa = await $.session.id()
  const dito = await passo($, 'proximo', { ...(await fatos($)), conversa })
  if (dito.acao !== 'enviar' && !dito.espera && retomando) retomando = '' // alguém já levou o bilhete, ou acabou
  if (dito.acao === 'nada') naoAntes = (await $.clock.now()) + 10_000 // outro processo cuida, ou acabou de sair
  if (dito.acao === 'limpar') await limpar($, dito.id, conversa, antes)
  else await responder($, dito, conversa)
}

async function responder($: EngineInterface, dito: Resposta, conversa: string) {
  if (dito.acao === 'avisar') {
    if (dito.espera) naoAntes = (await $.clock.now()) + PAUSA
    if (dito.ate_mensagem) naoAntes = Infinity
    if (dito.motivo === avisado) return // o mesmo motivo não enche o chat
    avisado = dito.motivo
    avisar($, `${dito.espera ? 'o pedido na caixa deste chat espera' : 'não troquei de conversa'}: ${dito.motivo}.`)
  }
  if (dito.acao !== 'enviar') return
  enviado = dito.id
  enviadoEm = await $.clock.now()
  // Sem esperar: a promessa só se resolve com o turno já aberto. Quem tira o pedido da caixa é o `turn.start`.
  void $.prompt.submit({ text: dito.texto })
    .then(r => (r.drop === undefined ? undefined : Promise.reject(new Error(r.drop))))
    .catch(async erro => {
      if (enviado !== dito.id) return // o turno começou
      enviado = ''
      await responder($, await passo($, 'cancelar', { id: dito.id, conversa, motivo: `o Claude Code recusou a mensagem: ${String(erro).split('\n')[0]}` }), conversa)
    })
    .catch(erro => avisar($, `o pedido na caixa deste chat falhou e continua lá: ${erro}`))
}

async function limpar($: EngineInterface, id: string, antiga: string, antes: number) {
  let motivo = ''
  chegou = false
  marcaDeMensagens = antes
  // A conferência leva segundos: a chave e o rascunho são lidos de novo, por último.
  const livre = await passo($, 'liberar', { id, conversa: antiga })
  if (livre.acao !== 'limpar') {
    marcaDeMensagens = -1
    await responder($, livre, antiga)
    return
  }
  const rascunho = (await $.prompt.read()).text.trim() !== ''
  if (rascunho) {
    motivo = 'há texto na caixa de mensagem'
  } else if (mensagens !== antes || parou || estado !== 'idle') {
    chegou = true
  } else {
    $.ui.status('YABook: trocando de conversa')
    limpando = antiga
    try {
      // Só agora: todo `claude -p` aberto daqui herda a variável, e nesta conversa ele levaria o bilhete.
      await $.env.set('YABOOK_TROCA', id)
      const saida = await $.command.run({ command: 'clear' })
      motivo = `a limpeza foi recusada${saida?.text ? `: ${saida.text}` : ''}`
    } catch (erro) {
      motivo = `a limpeza foi recusada: ${erro}`
    }
  }
  const nova = await $.session.id()
  marcaDeMensagens = -1
  limpando = ''
  if (nova === antiga) {
    await $.env.set('YABOOK_TROCA', undefined)
    if (chegou) motivo = 'chegou mensagem no instante da troca'
    await responder($, await passo($, 'cancelar', { id, conversa: antiga, motivo, de_novo: chegou || parou || rascunho }), antiga)
    return
  }
  retomando = id
  medir = true
  rodando = agendadas = []
  resposta = ''
  // Se isto falhar, a variável fica: é por ela que o hook da próxima mensagem liga as conversas e entrega o bilhete.
  const dito = await passo($, 'retomar', {
    id, conversa: nova, transcript: (await $.session.info()).transcriptPath,
  })
  await $.env.set('YABOOK_TROCA', undefined)
  vista = nova
  if (dito.acao !== 'enviar') retomando = ''
  if (dito.acao === 'enviar' && mensagens !== antes) {
    // Chegou mensagem durante a troca. Se abriu turno, levou o bilhete; se era recado guardado, não abriu. O pedido volta
    // à caixa e sai quando o chat parar, com o bilhete só se ele ainda não foi.
    await passo($, 'cancelar', { id, conversa: nova, motivo: 'chegou mensagem durante a troca' })
    return
  }
  await responder($, dito, nova)
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const saida = await next(e)
    try {
      const entrada = (await $.env.get('CLAUDE_CODE_ENTRYPOINT')) ?? ''
      if (entrada.startsWith('sdk')) return saida // `claude -p` e programas: a conversa acaba com a resposta
      const config = await $.env.get('YABOOK_CONFIG')
      const casa = (await $.env.get('USERPROFILE')) || (await $.env.get('HOME')) // no Windows, o Python usa a primeira
      const pasta = config ? config.replace(/[\\/][^\\/]*$/, '') : `${casa}/.config/yabook`
      marca = `${pasta.replace(/^~(?=[\\/])/, casa ?? '~')}/troca/ligado.json`
      aberto = await $.clock.now()
      rodando = agendadas = (await $.session.turns()) === 0 ? [] : undefined
      $.clock.every(VIGIA, () => void vigiar($).then(() => ritmo($)))
      void vigiar($)
    } catch (erro) {
      $.ui.log(`YABook: troca de conversa indisponível: ${erro}`, { to: 'debug' })
    }
    return saida
  })

  on('session.state', async ($, e, next) => {
    estado = e.status
    if (e.status !== 'waiting') esperando = 0
    else if (!esperando) esperando = await $.clock.now()
    return next(e)
  })

  on('session.stop', async ($, e, next) => {
    parou = true
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    if (e.origin?.kind === 'plugin' && e.text.includes('<yabook-pedido ')) return next(e) // o turno que este mod abriu não é mensagem de ninguém
    mensagens++
    parou = false
    naoAntes = 0
    avisado = ''
    mexeu = await $.clock.now() // mesmo desligado: quem liga e sai do chat também chega à pausa
    return next(e)
  })

  // O turno do pedido começou de verdade: só agora ele sai da caixa. Se isto falhar, a gravação da conversa diz.
  on('turn.start', async ($, e, next) => {
    // Só o Stop da resposta diz o que ficou rodando; turno que acaba por erro ou limite não chega lá.
    if (e.agentId === undefined) {
      rodando = agendadas = undefined
      resposta = ''
      // Mensagem passou à frente da limpeza, que vai parar em `session.load`: este turno não pode deixar a variável a quem abrir.
      if (limpando && (await $.session.id()) === limpando) await $.env.set('YABOOK_TROCA', undefined)
    }
    const id = enviado
    if (id && e.agentId === undefined && e.text.includes(id)) {
      enviado = retomando = ''
      void $.session.id().then(conversa => passo($, 'comecou', { id, conversa }))
        .catch(erro => $.ui.log(`YABook: pedido ${id} sem baixa: ${erro}`, { to: 'debug' }))
    }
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
    mexeu = await $.clock.now() // mesmo desligado: quem liga e sai do chat também chega à pausa
    if (medir) {
      medir = false
      const conversa = await $.session.id()
      const { tokens } = (await $.session.usage()).context
      void passo($, 'nasceu', { conversa, tokens }).then(dito => dito.aviso && avisar($, `${dito.aviso}.`), () => undefined)
    }
    void vigiar($)
    if (sinal) {
      const fim = `${sinal}.etapa`
      void $.fs.exists(fim).then(async ha => ha && gatilho($, await $.session.id(), 'etapa'))
        .catch(erro => $.ui.log(`YABook: conferência da etapa falhou: ${erro}`, { to: 'debug' }))
    }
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
    // A própria pessoa limpou: o chat continua ligado, ou desligado de propósito, na conversa nova.
    if (e.reason === 'clear' && versao !== undefined && !trocando) {
      const antiga = e.sessionId
      $.clock.after(1_000, async () => {
        try {
          const conversa = await $.session.id()
          const dito = await passo($, 'seguir', { antiga, conversa })
          escutar($, dito.ligado ? dito.sinal : '')
          vista = conversa
        } catch (erro) {
          $.ui.log(`YABook: troca de conversa não seguiu a limpeza: ${erro}`, { to: 'debug' })
        }
      })
    }
    return saida
  })
}
