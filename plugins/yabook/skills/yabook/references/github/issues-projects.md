# Issues e Projects no GitHub

Toda mudança relevante mantém a sequência:

```text
Demanda -> Issue -> Branch -> Implementação -> Commit -> PR -> Merge -> Release
```

Não trabalhe duas issues na mesma branch.

`issue package` mantém descrição estável, sem lista de demandas ou pendências;
novos pedidos dispensam atualizar a issue. Issues e PRs não contêm checklists.
Ajustes pontuais via `bypass` ou
`auto` podem dispensar issue e branch própria, com commit documentado. Consulte
`artefatos/issue-package.md` para pacotes e `bypass.md` para ajustes pontuais.

`issue` propõe o artefato; `do issue` cria o conteúdo aprovado. Use título
objetivo, labels oficiais úteis à organização e `Size` no Project.

Na criação individual ou pacote, responsável padrão é a pessoa que envia as
mensagens, com identidade GitHub confirmada; preserve escolha explícita. Conta
autenticada não prova identidade. Na dúvida, não suponha e informe a pendência.
Após criar, confirme responsável, Project, status e Size. Com Tasks configurado,
confirme a tarefa pela issue e crie-a se ausente, sem duplicar. Falhas e campos
não confirmados são pendências explícitas, não conclusão integral.

Labels oficiais:

- tipo: `bug`, `feature`, `docs`, `refactor`;
- domínio: `frontend`, `backend`, `infra`, `ui/ux`, `architecture`, `process`,
  `ai`, `tooling`;
- especial: `epic`.

Sugira uma ou mais labels canônicas quando elas melhorarem a organização da
demanda; não exija uma combinação fixa de categorias. Cada projeto deve adotar
essa nomenclatura sem criar variações de nome.

## Size

| Size | Uso |
| --- | --- |
| `1` | Entrega curta com escopo claro, abordagem conhecida e validação direta na mesma sessão. |
| `2` | Uma sessão longa ou duas curtas, com motivo concreto como investigação, integração ou revisão adicional. |
| `3` | Cerca de um dia ou validação fora do código. |
| `4` | Vários dias; outra equipe, QA ou retrabalho. |
| `5` | Semana ou mais; proponha divisão. |

Mede a entrega com agentes de IA (sessão, revisão e validação), não código
manual. Cresce com validação externa, regra indefinida e espera por terceiros.
Código que cabe numa sessão é `1`; `2`+ exige motivo fora do código. Risco
resolvido na sessão não conta; estimativa atribuída não é corrigida depois.

`Size` é campo do Project, nunca label ou parte do título. Toda issue relevante
recebe o valor quando o projeto usa YA LABS. Se a ferramenta não conseguir
preenchê-lo, informe o valor para ajuste manual.

Colunas recomendadas: `Backlog`, `Pendente`, `Em andamento`, `Concluído` e
`Ideias futuras`. Quando o Project tem coluna de épicos, issue `epic` aberta fica
nela, não no `Backlog`; o espelhamento do YABook Tasks faz essa troca.

### Conferência automática antes da branch

Para ativar a conferência no hook, versione `.yabook/issue-project.json` na
raiz com `{"project_id":"<ID GraphQL do Project>"}`. Obtenha o ID com
`gh project view <número> --owner <organização> --format json --jq .id`.

Ao criar ou vincular uma branch com `gh issue develop`, o hook exige que a
issue pertença ao Project configurado e que o campo `Size` desse item seja de
1 a 5. Se a consulta falhar, o hook informa que não conseguiu verificar os dados.
A listagem com `gh issue develop --list` continua sendo uma consulta. A criação
da issue pode ocorrer antes, para permitir cadastrar o Project e preencher Size.
