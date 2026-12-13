# Delegação a subagentes

Use subagentes em épicos ou sequências de issues quando houver frentes
independentes que possam avançar ao mesmo tempo e o ganho superar o custo de
coordenação. Não os exija em tarefas simples ou sem paralelismo útil.

## Planejamento

- Mapeie issues, dependências, critérios de aceite e arquivos envolvidos antes
  de delegar.
- Delegue em paralelo somente frentes sem dependência entre si e sem edição
  concorrente dos mesmos arquivos. Execute em sequência quando uma frente
  precisar da decisão, resultado ou alteração de outra.
- Delimite para cada subagente issue, resultado esperado, critérios de aceite,
  arquivos e validações. Não delegue uma instrução vaga como “resolva o épico”.
- Para issues distintas, mantenha branches e worktrees isolados por issue. Em
  trabalho na mesma issue, delegue análises ou partes independentes e evite
  escritores simultâneos no mesmo arquivo ou worktree.

## Autorizações e coordenação

- A delegação não cria nem amplia autorização. Sem `auto` explícito na conversa
  principal, cada subagente mantém as autorizações vigentes e os limites do
  ambiente.
- Quando `auto` já estiver explicitamente ativo, o subagente herda o modo e as
  autorizações somente para o objetivo e o escopo que recebeu. Isso não altera
  permissões do ambiente, não autoriza outras issues e não ativa `auto` em outra
  conversa ou sessão.
- O agente principal coordena dependências, acompanha o escopo e integra os
  resultados. Cada subagente retorna arquivos alterados, commits, validações,
  bloqueios e decisões pendentes.
- Antes de integrar, o agente principal revisa cada resultado contra o escopo e
  os critérios de aceite, resolve conflitos e valida o conjunto combinado.
  Também mantém issues, branches, Projects e YABook Tasks coerentes; delegar não
  substitui esse acompanhamento.

\n