# Agentes YABook e fluxo dinâmico do Tasks

Planejado em 13/12/2026 ([issue #690](https://github.com/ya-labs/YABook/issues/690),
[sessão](../sessoes/2026-12-13-agentes-yabook.md)). O contexto da discussão fica
no anexo `planejamento-358.md` da tarefa @358 do Tasks; o andamento das entregas
fica no GitHub.

## Objetivo

Retomar qualquer frente de trabalho em outro chat, provedor ou máquina sem
reexplicar o contexto, e enxergar no Tasks qual agente trabalha em quê.

## Decisões

- **Identidade.** `$n` identifica o agente, `@n` a tarefa ou épico e `#n` a
  issue. `$n` é permanente e não é reaproveitado: o agente concluído fica no
  histórico com o mesmo número, e uma frente nova recebe agente e chat novos.
- **Provedor.** Aparece como rótulo ao lado do agente (`$1 claude`, `$1 codex`)
  e não faz parte do identificador. Na troca de provedor o agente continua `$1`.
- **Título do chat.** `$n · <frente> (@n)`, aplicado na sessão do Claude e no
  nome da conversa do Codex.
- **Fonte de verdade.** O registro de agentes fica no backend do Tasks. O vínculo
  com o chat atual é `{provedor, máquina, id da conversa}`.
- **Conversas.** Transcrições não são versionadas. O Tasks guarda um resumo por
  rodada (pedido, decisões, resultado e próximo passo) e o caminho da
  transcrição local. Exportar só sob demanda, filtrada e sem segredos, como
  anexo da tarefa.
- **Rastreio.** Cada evento e rodada do Tasks grava provedor, conversa e `$n`.
- **Organização.** Antes de distribuir trabalho, o agente pergunta o recorte
  (Pessoal, Trabalho, Tudo ou épicos específicos) e sugere a distribuição para
  revisão humana. Épicos que só aguardam repasse ficam fora do trabalho ativo.
- **Ajustes no caminho.** Achados fora do escopo da frente registram origem,
  impacto e destino, e são triados depois; só viram tarefa por decisão da pessoa.
- **Sem fila própria.** O agente não tem fila de tarefas: a ordem vem das filhas
  do épico e das dependências. A frente nasce na primeira rodada do chat, com a
  tarefa ativa.

## Entregas

Toda a parte de agentes fica no épico #692, ciclo a ciclo.

### Agora — identidade e retomada

1. **Registro de agentes** (#693). `$n` no backend do Tasks com vínculo
   `{provedor, máquina, id}`; criar, vincular, trocar de chat e concluir; uma
   frente principal e as tarefas recentes; vínculo de outro chat com aviso de
   uso concorrente nas últimas 2 horas. Validar a retomada após sete dias e sem
   transcrição, inclusive de Claude para Codex.
2. **Lembretes por agente** (#694, #730). `agente:$n` entrega ao chat vinculado
   em qualquer provedor; `agente:<provedor>` segue valendo para os antigos.
   `conversa:` ficou como `provedor:id`, porque o id já é único entre máquinas.
   O quadro mostra a frente do `$n`, o autor e separa aguardando de entregue.
3. **Título do chat** (#695). `$n · <frente> (@n)` pelo `sessionTitle` do hook
   no Claude e pelo `thread/name/set` do app-server no Codex.
4. **Painel Agora** (#705). A extensão do VS Code agrupa os chats por `$n`.
5. **Achados** (#729). Origem, impacto, destino e triagem pela pessoa.

### Visão Agentes

1. **Selo no card** (#737). `$n` com os provedores da conversa no card e no
   painel da tarefa.
2. **Ficha do agente** (#738). Frente, tarefas recentes, achados pendentes com
   triagem, chats e lembretes, aberta pelo selo.
3. **Lista global** (#739). Agentes ativos com recorte Pessoal, Trabalho, Tudo
   ou épicos, pela frente do agente; Pessoal segue a regra do quadro (marca
   `pessoal` ou sem demanda e projeto na cadeia).

### Depois

- **Kanban.** Backlog para ideias, Pronto para dev com contexto e dependências
  resolvidas, esperas e repasses recolhidos com motivo e prazo. Exige migrar o
  estado das tarefas existentes.

### Futuro (não aprovado)

- Assistente no Tasks Web que registra pedidos por texto ou voz.
- Chat coordenador que encaminha assuntos mistos à frente certa.
- Registrar um pedido para a frente de outro projeto sem trocar de janela.

## Decisões em aberto

- Disputa de um agente entre máquinas: `task agente lista` aponta números
  repetidos entre sincronizações, mas não decide qual vale.
- Provedor e limite de uso do assistente web.
- Tempo para considerar um agente sem atividade recente.

O aviso para um chat desativado deixou de ser problema: `agente:$n` chega ao
chat vinculado no momento.
