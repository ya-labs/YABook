# Sessão de planejamento — agentes YABook

Data: 2026-12-13
Rastreabilidade: [issue #690](https://github.com/ya-labs/YABook/issues/690)

## Contexto

A pessoa trabalhava com quatro chats ao mesmo tempo no Claude: ajustes avulsos
e dois épicos. Quando os tokens do Claude acabaram, passou para o Codex e
precisou explicar de novo o que cada chat fazia. A sessão começou por voz no
Codex e continuou no Claude, retomando a conversa a partir do arquivo local do
Codex. Esse próprio uso mostrou que a retomada dependia de a transcrição estar
na mesma máquina.

Durante a sessão apareceram três falhas do hook em que uma conversa assumia a
tarefa de outra; todas foram corrigidas e serviram de evidência para o rastreio
por conversa:

- [#649](https://github.com/ya-labs/YABook/issues/649): issue criada ia para a
  tarefa ativa de outra conversa da mesma máquina.
- [#657](https://github.com/ya-labs/YABook/issues/657): a troca de branch lia a
  pasta errada com `cd pasta;`.
- [#667](https://github.com/ya-labs/YABook/issues/667): a trava de Git avaliava
  a pasta do evento, não a do `cd`, e lia texto de heredoc como comando.

## Decisões aprovadas

- Agente identificado por `$n` permanente, sem reaproveitamento.
- Provedor como rótulo ao lado do agente, fora do identificador.
- Título do chat `$n · <frente> (@n)`.
- Registro de agentes no backend do Tasks, com vínculo
  `{provedor, máquina, id da conversa}`.
- Transcrições não versionadas; resumo por rodada no Tasks e caminho da
  transcrição local.
- Cada evento grava provedor, conversa e `$n`.
- A primeira entrega se divide em registro de agentes, lembretes por agente e
  título do chat.

## Pendências

- Disputa de um agente entre máquinas e aviso para chat desativado.
- Viabilidade de renomear o chat no Claude e no Codex.
- Provedor e limite de uso do assistente web, ainda como proposta futura.

## Impactos

- Lembretes (#609) passam a ser endereçados por `$n`.
- O Kanban muda de colunas numa entrega posterior, com migração das tarefas.
