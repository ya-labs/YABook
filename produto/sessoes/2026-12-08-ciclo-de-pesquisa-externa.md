# Sessão de planejamento — ajustes e pesquisa externa

Data: 2026-12-08
Rastreabilidade: [issue #424](https://github.com/ya-labs/YABook/issues/424)

## Contexto

O YABook mudou bastante nos últimos meses, com o Tasks, a extensão do VS Code e
a memória com contexto. As issues abertas antes de dezembro não refletiam mais o
produto. A pessoa desenvolve o que é conveniente para o próprio trabalho e
conhece pouco das ferramentas externas. A extensão do VS Code é pouco usada
porque o que oferece hoje não é tão útil quanto ela imaginava. Também apareceu
uma tarefa com o código da demanda no título (@209), apesar do campo próprio de
demanda.

## Decisões aprovadas

- Encerrar #16, #60, #63, #64, #86 e o PR #15 como não planejados. O novo ciclo
  parte apenas de issues novas.
- Manter a regra de título entre máquinas
  ([#421](https://github.com/ya-labs/YABook/issues/421)). A @209 foi corrigida
  na sessão; a issue trata as tarefas gravadas por plugin desatualizado.
- Fazer uma pesquisa ampla de ferramentas e soluções externas
  ([#422](https://github.com/ya-labs/YABook/issues/422)), cobrindo o YABook
  inteiro: skill e plugin, Tasks, memória e extensão.
- Começar a pesquisa por uma entrevista sobre o uso diário.
- Usar como critérios de corte: local-first, genérico, útil no dia a dia de quem
  trabalha sozinho ou em equipe pequena e de baixo custo de manutenção.
- Publicar o relatório como página para leitura e comentários.
- Triar o relatório com a pessoa antes de qualquer adoção
  ([#423](https://github.com/ya-labs/YABook/issues/423)).
- Tratar o uso de tokens, que está alto, no planejamento seguinte.
- Retirar o repasse temporário de julho e agosto, que ainda citava o YABook
  Desktop descontinuado.

## Hipóteses não decididas

- A @209 surgiu porque o plugin do PC trabalho é anterior à #408.
- As áreas iniciais da pesquisa e as ferramentas citadas são candidatas: fluxos
  com especificação antes do código, memória para agentes, servidores MCP,
  tarefas e tempo, extensões de VS Code, automação de releases e custo de IA. A
  entrevista pode mudar a prioridade.
- Guardar uma cópia do relatório em `produto/pesquisas/`, área prevista no
  README do produto.

## Entrevista de uso

- O trabalho acontece no VS Code, pela extensão do Claude Code.
- A extensão do YABook é aberta de vez em quando, quase só pelos diffs.
- O quadro do Tasks fica aberto o dia todo, mas só o quadro e as fichas são
  usados. Com muitos chamados, as informações se misturam e fica difícil
  diferenciá-las.
- A pessoa não tem opinião formada sobre a memória; cabe ao agente avaliar se o
  uso é bom.
- No PC trabalho, a pouca RAM limita o que pode rodar ao mesmo tempo.
- A maior dor é ler o texto do agente: a leitura longa tira a concentração.
- Não há restrição prévia a serviço na nuvem, conta paga ou terceiros.

Com isso, a pesquisa prioriza:

- apresentar o trabalho do agente com menos leitura;
- dar clareza a um quadro com muitos itens;
- revisar diffs dentro do VS Code;
- avaliar a memória pelo agente;
- preferir soluções leves em memória RAM.

Ficam para depois, fora deste ciclo, duas ideias ligadas ao sistema de chamados
da empresa: uma extensão para os chamados e um quadro próprio vinculado a ele.

## Pendências

- Confirmar a versão do plugin no PC trabalho.

## Impactos

- O roadmap deixa de listar capacidades já entregues como sequência aprovada.
- Ideias novas passam pela triagem antes de virar issue; não há backlog herdado.

A sequência está em [roadmap.md](../planejamento/roadmap.md).
