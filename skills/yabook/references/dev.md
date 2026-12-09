# Desenvolvimento orientado pela issue

## Objetivo

Desenvolver até a validação, incluindo os pré-requisitos operacionais.

`dev` cria a issue, prepara a branch e implementa até validar. Commit, PR e
merge dependem de autorização, inclusive quando encadeados.

Registre fatores no início e cobertura no fechamento ([Size](task/size.md)).

Com YABook Tasks, rode `task start` ao mudar para outra demanda identificada (geral
fica no épico); branch, PR e merge avançam a tarefa pelo hook, e sem PR use
`task issue --fase revisao --registro <resumo>`.

Em `auto`, implemente, valide e organize commits sem `do` ou checkpoint aprovado.
Escolha issue, pacote ou ajuste pontual documentado; este dispensa issue/branch.
Operações remotas dependem do pedido. As travas abaixo valem fora de `auto`.

## Profundidade

### `$yabook dev quick`

Tarefa pequena, clara e de baixo risco; rota `C3`.

- use issue, brief ou conversa como fonte principal;
- abra inicialmente no máximo 3 arquivos diretamente relacionados;
- não consulte GitHub quando issue e branch já estiverem confirmadas;
- dispense documentação geral e revisão de arquitetura;
- valide o escopo;
- pare diante de ambiguidade material;
- informe o motivo antes de ampliar.

### `$yabook dev`

Fluxo `C3`: inspecione, implemente, valide e entregue `Como testar` e relatório.

### `$yabook dev step`

Use quando houver um checklist ativo e a pessoa quiser desenvolver somente a
etapa atual. É uma rota `C3`.

- execute apenas a etapa marcada como atual;
- se não houver etapa atual inequívoca, pare e peça definição;
- não avance sem confirmação;
- execute conforme o contexto do checklist, definido em `steps.md`;
- em `desenvolvimento`, validação, preparação, commit e PR não viram etapa
  própria; exija issue e branch compatíveis;
- nos contextos `init`, `planejamento` e `discussão`, não exija issue ou branch
  e não implemente nem crie arquivos sem a autorização aplicável;
- avance só por confirmação explícita ou ação inequívoca da pessoa.

Em `desenvolvimento`, entregue relatório técnico e `Como testar`; nos demais
contextos, só o resultado para parecer antes de avançar.

### `$yabook dev full`

Use para demanda complexa sob pedido explícito. É uma rota `C4`.

Investigue documentação, arquitetura e impactos; justifique a profundidade e
leia em lotes filtrados. `full` não amplia escopo nem permissões.

## Descoberta da demanda

1. Reuse workspace, branch, issue, brief e regras locais válidos.
2. Sem workspace resolvido, aplique `workspace.md` e valide o remote.
3. Inspecione uma vez conforme `git/checkpoint.md`.
4. Identifique a issue pela conversa, branch ou referência.
5. Prefira brief válido; releia a fonte longa diante de lacuna.
6. Confirme a demanda; em pacote, use o pedido/documento atual, sem atualizar a issue.
7. Consulte GitHub somente quando faltar informação da issue, vínculo, status
   ou preparação da branch.
8. Se mais de uma issue for plausível, peça a escolha.
9. Sem issue adequada e com demanda delimitada, crie-a conforme o contrato:
   título, corpo, labels oficiais, responsável e Size no Project; confirme
   os campos e a tarefa conforme `artefatos/contratos.md`. Informe a criação,
   sem exigir `do issue` separado.
10. Reutilize issue existente; ambiguidade material exige esclarecimento.
Ajuste pontual autorizado por `bypass` ou elegível em `auto` pode dispensar issue.
Se workspace, branch e issue apontarem para repositórios incompatíveis,
interrompa antes de qualquer escrita.

### Caminho rápido

Quando workspace, issue, branch e demanda já estiverem inequívocos:

- não consulte `contexto.md`, GitHub, memória ou documentação geral;
- leia somente instruções e arquivos diretamente relacionados à mudança;
- use buscas direcionadas antes de abrir documentos;
- edite em uma rodada e valide em outra, salvo falha ou descoberta relevante;
- justifique ampliações.

## Preparação automática

Com issue existente ou criada, `dev` aciona sem pedir `do branch` separado:

- avaliar checkpoints pendentes;
- atualizar a base necessária;
- criar ou trocar para a branch da issue;
- publicar e vincular a branch à issue quando necessário;
- atualizar o status da issue para `Em andamento`;
- ler o contexto necessário;
- editar código e documentação dentro do escopo;
- executar testes, validações e correções da implementação.

Use branch `numero-descricao-curta`. Não misture issues na mesma branch.
Em pacote, documente commits e use merge commit no PR. Em dupla, mesma branch
por turnos; consulte `artefatos/issue-package.md` quando faltar coordenação.
Ao criar a branch, aplique `github/branches.md`: use
`createLinkedBranch`, confirme o nome em `issue.linkedBranches` e só então
prepare o tracking local. Se o vínculo nativo não estiver disponível, informe o
fallback manual sem apresentar a branch apenas publicada como vinculada.

## Limites

`dev` sozinho não amplia:

- ampliar escopo ou decidir produto;
- incluir mudanças alheias à issue;
- criar commit;
- fazer push de commits de implementação;
- abrir Pull Request;
- fazer merge ou release.
- rebasear a branch: mesmo quando a base precisar de atualização, interrompa e
  indique `$yabook rebase`; a mutação exige `$yabook do rebase`.

Interrompa diante de decisão pendente, conflito, risco relevante, dependência
externa ou critério de aceite impossível de validar.

## Orientação de teste no contexto de desenvolvimento

Ao concluir a etapa, faça a curadoria de `memory.md` com `learning.trigger: dev`:
só descobertas não óbvias e comprovadas; `learn` em automatic, proposta em manual.
No relatório, informe `Memória atualizada: <assunto>` ou que não houve novidade.

Ao concluir a implementação, `dev` e `dev step` em `desenvolvimento` apresentam
`Como testar` com passos específicos da alteração. `init`, `planejamento` e
`discussão` relatam investigação, decisão ou análise, sem simular validação.

Inclua, quando aplicável:

1. pré-requisitos para executar a validação;
2. comandos de testes automatizados;
3. ações manuais em ordem;
4. resultado esperado em cada verificação relevante.

Separe o que o agente executou do que depende da pessoa; não repita comando que
falhou nem invente procedimento sem evidência; sem teste aplicável, diga o motivo.

Também se aplica ao `dev` encadeado, dentro do escopo da issue.

Toda execução de `dev` de desenvolvimento também deve apresentar um relatório
técnico com os títulos exatos abaixo. Esse bloco não pode ser substituído por
resumo livre, lista de alterações, seção `Agora`, seção `Validações` ou texto
equivalente.

```md
## Desenvolvimento realizado

### O que foi feito

### Como foi feito

### Por que foi feito assim

### Observações para revisão
```

Explique mudanças, implementação, motivos e pontos pendentes de revisão.

Em `dev step` de desenvolvimento, mantenha `Como testar` e o relatório técnico
focados somente na etapa executada.

## Composição

Execute comandos encadeados da esquerda para a direita, reaproveitando o estado:

```text
$yabook dev & do pr
$yabook dev & do merge
```

- `dev & do pr`: prepara, implementa, valida, cria commits coerentes, envia a
  branch e cria ou atualiza o PR.
- `dev & do merge`: executa o fluxo anterior, valida as condições do PR e faz o
  merge.

Não peça confirmações intermediárias para pré-requisitos já autorizados pelo
objetivo. Fora de `auto`, nunca faça merge sem `do merge`; em `auto`, o pedido
de merge deve ser explícito, sem exigir essa sintaxe.

## Tarefa de origem

Quando a issue cobrir o mesmo trabalho de uma tarefa existente (a ativa ou a
citada), confira o vínculo logo após criar a issue e antes de preparar a branch.
Use `task edit <id> --issue dono/repo#n` para registrar a referência na tarefa
de origem se o hook ainda não a vinculou. O hook pode reaproveitar uma tarefa
ativa aberta sem issue quando o título normalizado ou a descrição coincidirem.
Quando a issue tiver outro título para o mesmo trabalho, selecione a tarefa de
origem e inclua `YABook-Tasks-Origem: @n` em uma linha separada do corpo antes
de criar a issue. O hook confere se `@n` corresponde à tarefa ativa.

Para uma entrega parcial, mantenha a tarefa de origem como pai. Use uma subissue
quando o pai já tiver issue no GitHub. Para uma tarefa ativa sem issue, uma
linha `YABook-Tasks-Pai: @n` no corpo explicita a relação ao hook, desde que
`@n` corresponda à tarefa ativa e ela seja uma história ou épico. Confira o vínculo do card filho após a criação.
A saída de `task review` inclui pares similares do mesmo dia em
`possiveis_duplicatas`.
