# Roadmap do YABook

Este documento registra a sequência aprovada para o ciclo atual. O estado
operacional de cada entrega permanece no GitHub.

## Ciclo atual: funcionalidades da triagem

Definido em 10/12/2026 na triagem da [issue #423](https://github.com/ya-labs/YABook/issues/423), a partir da
[pesquisa externa](../pesquisas/2026-12-08-ferramentas-externas.md) e das dores
relatadas: retomar tarefas ao trocar de agente, acompanhar vários chats e ler
menos texto do agente. A prioridade é funcionalidade; a redução de consumo fica
para o ciclo seguinte.

1. [Retomar tarefas entre agentes pelo registro automático de cada rodada (#453)](https://github.com/ya-labs/YABook/issues/453).
2. [Compactar os cards e organizar o quadro do Tasks com muitos itens (#456)](https://github.com/ya-labs/YABook/issues/456).
3. [Padronizar respostas curtas do agente nos turnos de desenvolvimento (#457)](https://github.com/ya-labs/YABook/issues/457).
4. [Medir a utilidade da memória injetada pelo hook (#455)](https://github.com/ya-labs/YABook/issues/455).
5. [Mostrar os chats ativos e seu estado na extensão do VS Code (#454)](https://github.com/ya-labs/YABook/issues/454) · depende da #453.
6. [Medir o contexto injetado pelos hooks do YABook (#459)](https://github.com/ya-labs/YABook/issues/459).
7. [Automatizar a versão e a release do plugin YABook (#458)](https://github.com/ya-labs/YABook/issues/458).

Decisões da triagem:

- Peças novas não injetam contexto a cada mensagem no caso comum.
- O cartão de turno vale só para turnos de desenvolvimento.
- O quadro mantém os rótulos aguardando (compacto, como ícone), pai e dependência.
- A extensão fica em segundo plano; um editor próprio derivado do VS Code foi descartado.
- O release-please vale só para o YABook.

## Próximo planejamento

- Uso de tokens da skill e do plugin, com os números da #459 e da #455.

## Ciclo de 08/12/2026: ajustes e pesquisa externa

Concluído: [#421](https://github.com/ya-labs/YABook/issues/421), [#422](https://github.com/ya-labs/YABook/issues/422) e [#423](https://github.com/ya-labs/YABook/issues/423), planejados na
[sessão de 08/12/2026](../sessoes/2026-12-08-ciclo-de-pesquisa-externa.md).

## Ciclos anteriores

Os documentos abaixo guardam as decisões que orientaram capacidades já
entregues:

- [Preparação de APKs](preparacao-de-apks.md): contrato de `apk` e `do apk`.
- [Eficiência de contexto da YABook Skill](eficiencia-de-contexto.md): issue #39
  e épico #46. A observabilidade externa, a memória semântica e a sincronização
  em background (#60, #63 e #64) saíram do roadmap em 08/12/2026.
- [YABook Tasks — V1](yabook-tasks.md): épico #156 e evoluções da #161.
