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
  impacto e destino, e são triados depois.

## Entregas

### Agora — identidade e retomada

1. **Registro de agentes.** `$n` no backend do Tasks com vínculo
   `{provedor, máquina, id}`; criar, vincular, trocar de chat e concluir; uma
   frente principal, fila de tarefas e uma tarefa em execução por vez; troca
   explícita de responsável com aviso de sessão concorrente. Validar a retomada
   após sete dias e sem transcrição, inclusive de Claude para Codex.
2. **Lembretes por agente.** `agente:$n` substitui `agente:<host>`, com entrega
   ao chat vinculado em qualquer provedor; `conversa:` usa o vínculo completo; a
   exibição separa pendente de entregue. Depende do registro de agentes.
3. **Título do chat.** Aplicar `$n · <frente> (@n)`, começando por verificar se
   é viável renomear a sessão do Claude por hook e a conversa do Codex sem
   depender de formato interno instável.

### Depois

- **Visão Agentes.** Selo no card, ficha do agente e lista global respeitando o
  recorte.
- **Kanban.** Backlog para ideias, Pronto para dev com contexto e dependências
  resolvidas, esperas e repasses recolhidos com motivo e prazo. Exige migrar o
  estado das tarefas existentes.
- **Avisos.** A base de lembretes e o sino já existem (#609, #610); falta o que
  depende dos lembretes por agente.

### Futuro (não aprovado)

- Assistente no Tasks Web que registra pedidos por texto ou voz.
- Chat coordenador que encaminha assuntos mistos à frente certa.
- Registrar um pedido para a frente de outro projeto sem trocar de janela.

## Decisões em aberto

- Disputa de um agente entre máquinas.
- Aviso pendente para um chat desativado.
- Provedor e limite de uso do assistente web.
- Tempo para considerar um agente sem atividade recente.
