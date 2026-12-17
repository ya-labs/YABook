# `$yabook plan retro`

Revisa se as melhorias do YABook funcionam como pretendido, a partir das
métricas, e propõe alternativas ao que não funciona. O gatilho é por entregas:
50 PRs integrados depois da cobertura da última revisão e pelo menos 3 dias
desde ela, para o efeito ter uso a medir. O painel mostra o contador e o
"fluxo concluído" lembra quando os dois batem; os limites ficam em
`tasks.retro` (`entregas`, `dias`, `repo`). Rodar antes continua permitido.
`plan review` continua revisando a coerência de um plano.

## Prévia (`plan retro`)

Para preparar um rascunho local com as fontes disponíveis, execute:

```text
python <skill>/scripts/yabook_plan_retro.py [--gravar-rascunho]
```

Na raiz do YABook, sem opções, é a prévia. Com autorização de escrita,
`--gravar-rascunho` cria `produto/revisoes/AAAA-MM-DD-retro-rascunho.md` sem
sobrescrever arquivos. O gerador usa a última marca, PRs integrados e
`yabook metricas --json`. As avaliações ficam pendentes de revisão humana.

O hook fornece contagens de atrito e regras bloqueadas/liberadas, sem conteúdo
de contratos ou causa. O rascunho as lista para conferência humana e registra
duração e tokens estimados (caracteres ÷ 4). No JSON final, `propostas` contém
só alternativas aprovadas; sua quantidade mede aceitação. Tokens da análise
humana ficam nas métricas de sessão do Tasks.

1. Leia a marca de cobertura da revisão mais recente em `produto/revisoes/`
   (última PR e data avaliadas). Sem revisão anterior, use a marca inicial do
   [README](../../../../produto/revisoes/README.md).
2. Liste os PRs integrados depois da marca:
   use o horário de integração do PR da marca para incluir entregas do mesmo dia.
3. Use os resumos disponíveis em `yabook_metricas.py --dias <dias desde a marca>` e
   as métricas da [linha de base](../../../../produto/planejamento/metricas.md)
   quando a melhoria comparar antes e depois.
   A aderência ao fluxo do painel aponta passos pulados (PR sem issue, issue
   sem card ou Size, commit direto) que viram candidatas a ajuste.
4. Leia os `atritos` do período no painel: os tipos mais frequentes são as
   primeiras candidatas a ajuste na skill, nos contratos ou no plugin, e a
   queda de um tipo depois do ajuste mostra que ele funcionou. Reincidências
   apontam prevenções que não pegaram.
5. Para cada melhoria entregue com efeito esperado, compare o pretendido com o
   observado e classifique: `funciona`, `parcial`, `sem efeito` ou `sem dados`.
   Correções (`fix`) valem pela reincidência nos mesmos arquivos.
6. Proponha no máximo três alternativas para `parcial` ou `sem efeito`, cada uma
   com métrica, como mecanismo e não texto; o resto, num épico.

Responda com a tabela do modelo, as propostas e a nova marca. Na prévia, não
grave arquivos nem crie issues.

## Gravação (`do plan retro`)

- Grave `produto/revisoes/AAAA-MM-DD-retro.md` pelo modelo do README, com a nova
  marca de cobertura, e o registro `AAAA-MM-DD-retro.json` ao lado: `data`,
  `cobertura` (`de_pr`, `ate_pr`, `de`, `ate`), `maquinas`, `agente`, `como_foi`
  (uma frase sobre fontes e limites), `avaliadas` (`entrega`, `avaliacao`,
  `issues` como `dono/repo#N`, a issue fechada pelo PR e não o número do PR,
  para ligar ao card) e `propostas` (`titulo`, `issue`).
- Copie os dois para o Tasks, que mostra a revisão na aba Revisões da tela
  Análises: `yabook_tasks.py revisao gravar --documento <md> --registro <json>`.
  O `gravar` troca PR pela issue que ele fechou (`prs_trocados`) e devolve
  `aviso` com o que segue sem card: confira antes de relatar.
- Crie issues só para as propostas aprovadas. Inclua `Como medir` quando houver um indicador automático que oriente uma decisão.
- Siga a entrega normal: issue, branch, commit e PR da revisão.
