# Pull Request e release

Consulte [contratos.md](contratos.md) antes de gerar, criar ou validar o PR.

## Pull Request

Escreva um título sem prefixo de tipo, direto pela entrega, por exemplo,
`Acompanhar perguntas por destinatário`. Ao preparar, criar ou atualizar
o PR, valide o título pelo [contrato canônico](contratos.md#cenários-de-contrato).
Antes da prévia, confira em `recent` o aprendizado da entrega inteira e registre só
o que faltar, por `memory.md` com `learning.trigger: pr`. Se o PR muda contrato
(regra, comando, fluxo), rode `contract-review --repo <raiz> --base <base>` e
atualize ou substitua os registros que o contradizem, no mesmo lote.
Use texto e bullets simples para explicar entregas e validações, sem checklists
ou caixas de progresso no corpo, inclusive em `Informações para IA`.

```md
## Resumo rápido

- Objetivo:
- Entrega:
- Issue:

Closes #numero

## O que mudou

-

## Observações

-
```

Inclua sempre o bloco `Informações para IA` de `contratos.md`, com contexto
factual útil para revisão ou continuidade.

PR de issue pacote consolida entregas e validações e usa merge commit para
preservar commits e descrições. Leia assuntos e corpos dos commits da branch
contra a base, incluindo os dois autores em trabalho compartilhado, e confira
o diff final. Não apresente como entrega algo removido ou revertido nem copie
uma lista de demandas da issue como prova de implementação. Se merge commit
estiver indisponível no repositório, informe o impedimento antes de escolher alternativa; não faça squash silenciosamente.
No ajuste pontual autorizado sem issue, omita `Closes` e registre a exceção.

Quando houver `pr brief` válido, use-o antes de reler issue, diff ou histórico.
Revalide a fonte somente se commits, diff, objetivo ou escopo mudarem.

## Release

Título:

```text
Publicar versão x.y.z
```

Corpo: objetivo, entrega, issue, mudanças, validações e observações. A tag aponta
para o commit integrado na branch principal.

Para conteúdo textual, use issue, diff e commits relevantes. Para criar,
atualizar, validar ou integrar, carregue `github/pr-release.md`,
`git/checkpoint.md` e `git/mutacoes.md`.

Em `do pr`, valide título, corpo, vínculo com a issue e contexto de IA antes de
criar ou atualizar o Pull Request.

No squash merge, rode `scripts/yabook_squash.py gh pr merge <n> --squash [--auto]`:
ele põe `Título do PR (#PR)` no assunto e o histórico da branch no corpo.

Merge pedido antes de o CI terminar ("PR e auto-merge", "merge quando passar")
usa `gh pr merge <n> --auto` com o mesmo método, assunto e corpo, se o
repositório tiver `allow_auto_merge` e a base exigir checks
(`branches/<base>/protection`); o GitHub integra quando passarem. Sem isso, o
`--auto` pode integrar na hora. Nessa situação, avise e obtenha autorização
para integrar imediatamente antes de executar.

Com auto-merge ativo, monitore em segundo plano se o host puder retomar ao
término. Consulte o estado do PR e os checks obrigatórios da revisão atual em
intervalos de ao menos um minuto. Checks verdes com PR aberto ainda são espera.
Sem retomada automática no host, registre o PR e a ação autorizada no card.
Consulte o estado no próximo turno e reaproveite o fechamento automático do Tasks.

- **Integrado** — informe o commit e prossiga com as etapas já autorizadas
  que dependem dele.
- **Fechado sem integrar** — encerre a espera e informe o estado do PR.
- **Check obrigatório falhou** — encerre a espera e informe o check e seu link.

PR criado sem merge pedido termina com a integração como `Próxima etapa`:
auto-merge enquanto o CI roda; merge quando já estiver liberado. Não encerre com
"aguardar merge" se só falta a pessoa autorizar. A sugestão não autoriza merge.
