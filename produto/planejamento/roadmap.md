# Roadmap do YABook

Este documento registra a sequência aprovada para o ciclo atual. O estado
operacional de cada entrega permanece no GitHub.

## Ciclo da equipe (proposta)

Proposto em 17/12/2026 ([épico #834](https://github.com/ya-labs/YABook/issues/834),
[sessão](../sessoes/2026-12-17-yabook-para-equipe.md)). Objetivo: um YABook estável que a
equipe use em partes separadas. Plano, medições e decisões pendentes em
[YABook para uso pela equipe](yabook-para-equipe.md).

1. Parar de atrapalhar: retirar as travas e limpar a medição.
2. Memória separada, com piloto.
3. Provar a memória contra as alternativas.
4. Método e Tasks separados.
5. Abertura para a equipe.

Confirmado o plano, os ciclos abaixo ficam suspensos até a quarta etapa.

## Ciclo de agentes (planejado)

Planejado em 13/12/2026 ([issue #690](https://github.com/ya-labs/YABook/issues/690),
[sessão](../sessoes/2026-12-13-agentes-yabook.md)). Objetivo: retomar qualquer
frente em outro chat, provedor ou máquina sem reexplicar o contexto. Decisões em
[Agentes YABook e fluxo dinâmico do Tasks](agentes-yabook.md).

1. Registro de agentes `$n` no Tasks, com vínculo ao chat atual.
2. Lembretes endereçados por agente.
3. Título do chat com o agente, após verificar a viabilidade.

Visão Agentes, Kanban e avisos ficam para o ciclo seguinte.

## Ciclo de métricas (planejado)

Planejado em 11/12/2026 ([issue #513](https://github.com/ya-labs/YABook/issues/513),
[sessão](../sessoes/2026-12-11-metricas-do-yabook.md)). Objetivo: medir o efeito
das melhorias do YABook e revisá-las periodicamente com `$yabook plan retro`.
Decisões e lista de métricas em [Métricas do YABook](metricas.md).

1. Coleta: resumo diário versionado por máquina, log de comandos, tokens reais,
   bloqueios e latência dos hooks, aprendizado de memória e origem espontânea ou
   pedida. Absorve o ciclo de tokens previsto antes.
2. Painel: `yabook metricas`, aba Métricas no Tasks e definição do `plan retro`;
   a [primeira revisão](../revisoes/2026-12-12-retro.md) rodou em 12/12, do PR
   #390 ao #560, e gerou as issues #565 a #568.
3. Medidores: medidor por issue, tempo da issue ao merge, aderência ao fluxo,
   Size contra horas e detecção de memória usada.
4. Efeito: memória vinculada automaticamente, ganchos de anexo e anotação e a
   automação do `plan retro`.

As issues são criadas onda a onda, começando pela coleta.

## Ciclo de 10/12/2026: funcionalidades da triagem (concluído)

Definido em 10/12/2026 na triagem da [issue #423](https://github.com/ya-labs/YABook/issues/423), a partir da
[pesquisa externa](../pesquisas/2026-12-08-ferramentas-externas.md) e das dores
relatadas: retomar tarefas ao trocar de agente, acompanhar vários chats e ler
menos texto do agente. A prioridade é funcionalidade; a redução de consumo fica
para o ciclo seguinte. Todas as entregas abaixo estão integradas na `main`.

1. [Retomar tarefas entre agentes pelo registro automático de cada rodada (#453)](https://github.com/ya-labs/YABook/issues/453) · [PR #461](https://github.com/ya-labs/YABook/pull/461).
2. [Compactar os cards e organizar o quadro do Tasks com muitos itens (#456)](https://github.com/ya-labs/YABook/issues/456) · [PR #463](https://github.com/ya-labs/YABook/pull/463).
3. [Padronizar respostas curtas do agente nos turnos de desenvolvimento (#457)](https://github.com/ya-labs/YABook/issues/457) · [PR #464](https://github.com/ya-labs/YABook/pull/464).
4. [Medir a utilidade da memória injetada pelo hook (#455)](https://github.com/ya-labs/YABook/issues/455) · [PR #465](https://github.com/ya-labs/YABook/pull/465).
5. [Mostrar os chats ativos e seu estado na extensão do VS Code (#454)](https://github.com/ya-labs/YABook/issues/454) · [PR #466](https://github.com/ya-labs/YABook/pull/466) · depende da #453.
6. [Medir o contexto injetado pelos hooks do YABook (#459)](https://github.com/ya-labs/YABook/issues/459) · [PR #467](https://github.com/ya-labs/YABook/pull/467).
7. [Automatizar a versão e a release do plugin YABook (#458)](https://github.com/ya-labs/YABook/issues/458) · [PR #468](https://github.com/ya-labs/YABook/pull/468).
8. [Marcar alterações do agente como revisadas e enxugar a barra lateral (#462)](https://github.com/ya-labs/YABook/issues/462) · [PR #469](https://github.com/ya-labs/YABook/pull/469), acrescentada ao ciclo depois da triagem.

Decisões da triagem:

- Peças novas não injetam contexto a cada mensagem no caso comum.
- O cartão de turno vale só para turnos de desenvolvimento.
- O quadro mantém os rótulos aguardando (compacto, como ícone), pai e dependência.
- A extensão fica em segundo plano; um editor próprio derivado do VS Code foi descartado.
- O release-please vale só para o YABook.

Pendências do ciclo:

- Ligar em Settings → Actions → General a criação de Pull Requests pelo GitHub Actions; sem isso o release-please não abre o PR de release.
- Decidir os `network.hosts` do `plugin.json` apontados por `claude plugin validate --strict`.
- Conferir no VS Code o painel Agora, o contador de revisão e o consumo de RAM da extensão.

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
