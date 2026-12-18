# Issues

Consulte [contratos.md](contratos.md) antes de gerar, criar ou validar a issue.

## Formato

- Título objetivo, sem prefixo de tipo.
- Sugira somente labels do catálogo oficial que melhorem a organização da
  demanda. Não exija combinação fixa de tipo e domínio.
- `Size` de `1` a `5` no Project; nunca como label ou no título.
- Issues são registros documentais: use texto ou bullets simples, sem checklists
  de progresso ou caixas para marcar desenvolvimento.

## `$yabook issue package`

Use [issue-package.md](issue-package.md) como contrato próprio: descrição geral
estável, sem lista de demandas, escopo evolutivo ou checklist. Uma branch
compartilhada por vez e um PR reúnem as entregas documentadas nos commits.
`do issue package` cria; `do issue` preserva uma prévia inequívoca de pacote.

Issue registra demanda estabelecida: hipótese validada e desenvolvimento decidido.
Antes de redigir, consulte a memória do assunto para não repetir investigação. Ao
criar, registre o diagnóstico validado que a originou, se for novidade, por
`memory.md` com `learning.trigger: issue`; a demanda em si fica na issue.

Ajustes pontuais via `bypass` ou `auto` podem dispensar issue; consulte essas
referências conforme a autorização ativa, sem criar vínculo fictício.

```md
## Resumo rápido

- Tarefa:
- Entrega esperada:
- Limite:

## Escopo

-

## Critérios de aceite

-

```

Inclua `Como medir` quando um indicador automático puder orientar uma decisão.
Registre o indicador, a decisão que ele orienta e a fonte dos dados. Se a fonte
ainda não coletar esse dado, inclua a coleta no escopo e nos critérios de aceite.
Quando os critérios de aceite bastarem para validar a entrega e não houver uma
decisão que dependa de indicador, omita a seção e registre o motivo em
`Informações para IA` (`Como medir — omitido: <motivo>`). Filha de épico ou de
planejamento com decisão pendente de uso costuma ter indicador.

Inclua sempre o bloco `Informações para IA` de `contratos.md`. Use-o somente
para contexto factual que altere execução ou continuidade.

## Saída de `$yabook issue`

Entregue os campos previstos em `contratos.md`: título, corpo, labels oficiais
sugeridas e `Size` para o Project. Não inclua justificativa, confiança,
autorização operacional ou sugestão de quebra no artefato final.

Para sugerir labels, carregue `github/issues-projects.md` e use o catálogo
canônico do YABook, mesmo que o repositório ainda não tenha todas as labels
configuradas. Não invente nomes, variações ou labels semânticas fora desse
catálogo.

## Classificação auxiliar

`$yabook issue classify` pode retornar labels, `Size`, justificativa curta,
confiança e sugestão de quebra quando `Size` for `5`. Mantenha justificativa,
confiança e sugestão de quebra em uma seção de análise auxiliar, separada do
artefato final da issue.

- `1`: ajuste rápido e baixo risco;
- `2`: tarefa pequena;
- `3`: tarefa média;
- `4`: tarefa grande com várias partes;
- `5`: alta incerteza; proponha divisão.

Para criar ou validar, confira Project, campos e itens equivalentes reais. A
criação com `do issue` valida o contrato antes de manter seu fluxo operacional.
Após criar, verifique responsável, Project, status e Size conforme `contratos.md`.
Com Tasks configurado, crie no GitHub por
`task issue criar --titulo <t> --corpo <arquivo.md> --size <n> [--label <l>] [--pai @N] [--tarefa @N] [--responsavel <login>]`:
issue, Project, Size, Status, sub-issue e card num comando. Ele não passa pelo hook:
informe o épico em `--pai` e a tarefa de origem em `--tarefa`. Com `pendencias` na
resposta, rode o comando de `completar`; não crie outra issue. Confirme a tarefa
vinculada independentemente da ferramenta de criação e reporte falhas como pendências
explícitas. Para issue já criada, use `task issue criar --ref dono/repo#n --size <n>`
ou, só para o card, `task issue --criar --ref dono/repo#n`.
Preparar a branch avança a mesma tarefa.

## Tarefa de origem

Quando a issue cobrir o mesmo trabalho de uma tarefa existente (a ativa ou a
citada), confira o vínculo logo após criar a issue e antes de preparar a branch.
Use `task edit <id> --issue dono/repo#n` para registrar a referência na tarefa
de origem se o hook ainda não a vinculou. O hook reaproveita a tarefa ativa
equivalente ou, num comando que cria uma issue só, a tarefa ativa aberta sem
issue que não seja épico nem planejamento. Tarefa ativa, aqui, é a escolhida
pela própria conversa com `task start`, nunca a sugestão da máquina; sem ela, a única tarefa aberta sem
issue de mesmo título ou descrição. Com várias, cria o card e avisa as
candidatas; sem nenhuma, avisa títulos parecidos, sem vincular. O Size do
Project chega ao card em segundo plano.
Inclua `YABook-Tasks-Origem: @n` em uma linha separada ao criar a issue
para uma tarefa aberta sem vínculo. A origem explícita independe da tarefa
ativa. O hook informa o card vinculado após a criação. Se a origem indicada
estiver arquivada ou não existir, ele avisa sem criar outro card.

Para uma entrega parcial, mantenha a tarefa de origem como pai. Use uma subissue
quando o pai já tiver issue no GitHub. Para uma tarefa ativa sem issue, uma
linha `YABook-Tasks-Pai: @n` no corpo explicita a relação ao hook, desde que
`@n` corresponda à tarefa ativa e ela seja uma história ou épico. Confira o vínculo do card filho após a criação.
Sem indicação explícita, o hook usa a história aberta da conversa ou a única
história aberta do épico com tarefas do mesmo repositório. Sem uma história certa,
a tarefa nasce no épico, se o repositório for o que tem mais cards nele. Nos demais
casos, fica sem pai e o hook informa como vinculá-la. O que está concluído não reabre.
A saída de `task review` inclui pares similares do mesmo dia em
`possiveis_duplicatas`.

Em remotos Gitea, consulte o [fluxo Gitea](../git/gitea.md).
