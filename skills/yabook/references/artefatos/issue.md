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
Com Tasks configurado, confirme a tarefa vinculada independentemente da ferramenta
de criação; se ausente, rode `task issue --criar --ref dono/repo#n` após preencher
o Project. Confira o Size copiado e reporte falhas como pendências explícitas.
O hook de criação reconhece `gh issue create`; integrações externas podem não
emitir evento de shell e exigem essa verificação explícita.
Preparar a branch avança a mesma tarefa.
