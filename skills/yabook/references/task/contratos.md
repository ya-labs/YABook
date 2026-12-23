# YABook Tasks: descrição e relatório

Leia ao criar uma tarefa pelo agente, ao atualizar `descricao` ou ao preencher
`relatorio_conclusao`.

## Contrato da descrição

Preencha `descricao` em Markdown com as seções abaixo ao criar um card direto no Tasks.
O card criado de uma issue guarda o texto dela, em qualquer formato; com issue
vinculada, aproveite os fatos e delimite a parte que pertence à tarefa.
Título, código, vínculo com a issue e tamanho continuam nos campos do card.
Preencha com fatos confirmados e indique o que ainda precisa ser definido.

```md
## Resumo rápido

- **Tarefa** — O que precisa ser feito.
- **Entrega esperada** — Resultado para quem vai usar ou receber a entrega.
- **Limite** — Até onde vai a tarefa.

## Escopo

- Mudanças incluídas nesta tarefa.

## Critérios de aceite

- Condições verificáveis para considerar a entrega concluída.

## Como medir

Inclua quando um indicador automático orientar uma decisão. Ao omitir, registre o motivo em `Informações para IA`.

## Informações para IA

- **Contexto confirmado e objetivo** — Situação atual e o resultado pretendido.
- **Decisões, limites e premissas** — Condições que orientam a execução.
- **Abordagem e pontos relevantes para continuidade** — O que outra sessão precisa saber para retomar.
- **Validações executadas ou esperadas** — Como verificar a entrega e o que já foi verificado.
- **Riscos, dependências e pendências** — O que pode afetar a entrega ou ainda depende de definição.
```

Para uma issue pacote, use **Resumo rápido** com Tarefa e Entrega esperada,
**Observações** com o contexto estável do pacote e **Informações para IA** com
os cinco campos do modelo acima. Para copiar os dois modelos no CLI, use
`add --help` ou `capture --help`. A validação do formato ocorre ao criar uma
tarefa nesses dois caminhos.

Atualize a descrição com `task edit --descricao` ou pelo card à medida que
mudarem as decisões, o escopo ou o aceite. Registre a mudança relevante e sua
origem no histórico (`edit --append`). Mantenha referências detalhadas que
ajudam a retomar o trabalho em anotações, como um inventário confirmado de
fontes ou uma regra de negócio.

## Contrato do relatório de conclusão

Ao concluir uma tarefa, preencha `relatorio_conclusao` com fatos confirmados
da entrega. O PR integrado preenche o relatório com o próprio texto; sem PR, use:

```md
## Resumo rápido

- **Objetivo** — O resultado que se pretendia alcançar.
- **Entrega** — O resultado que foi efetivamente entregue.
- **Issue ou PR** — Referência, se houver.

## O que mudou

- O que foi feito e como a entrega foi implementada.

## Observações

- Validações executadas, resultados e pendências relevantes.

## Informações para IA

- Decisões, restrições e pontos úteis para retomar o trabalho, quando houver.
```

O card exibe o relatório logo abaixo da descrição enquanto a tarefa estiver em
Concluído. A descrição continua explicando o objetivo e o escopo da tarefa.
Acrescente ou revise o relatório pelo modo Editar do card ou com
`task edit --relatorio-conclusao`. Na conclusão manual, grave o relatório junto
com a nova coluna. Se a tarefa for reaberta, revise o relatório na próxima entrega.

Ao concluir pela integração de um PR, o fluxo usa o título ou o corpo do PR e
inclui o vínculo quando o card ainda estiver sem relatório. O conteúdo segue
as mesmas regras de confidencialidade da descrição. Em tarefas concluídas
com informação insuficiente, deixe o relatório pendente de preenchimento.
