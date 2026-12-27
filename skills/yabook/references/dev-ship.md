# Entrega completa com `do dev ship`

`$yabook do dev ship [demanda]` autoriza desenvolver, publicar, integrar e
sincronizar no escopo do pedido.
Sem `do`, `dev ship` apresenta o fluxo e a etapa pendente.

## Fila de issues

`$yabook do dev ship #609, #610` executa entregas independentes em sequência,
na ordem informada. Cada número identifica uma issue do repositório atual e
mantém seu próprio ciclo de branch, implementação, commit, PR, checks e merge.
Só comece a próxima issue depois que a anterior estiver integrada. Não reúna
issues diferentes na mesma branch ou PR.

Separe a lista por vírgula. Aceite referências `#n` ou números simples quando
forem inequívocos no repositório atual. Rejeite itens vazios, números
duplicados, issues sem acesso, encerradas sem entrega pendente ou referências a
repositórios diferentes antes de iniciar a fila. Se uma entrega parar por
falha, conflito, revisão ou dependência externa, interrompa a fila e informe a
issue e a etapa pendente; retome por ela sem repetir entregas já integradas.
Uma falha não autoriza pular para itens posteriores.

Valide dependências e estado de cada issue antes de iniciar. A dependência
entre issues ordena a fila, mas não combina seus escopos. Aplique
`do dev ship` separadamente a cada item, com a mesma autorização concedida à
fila. Operações remotas, revisão exigida e proteções continuam valendo.

No GitHub, `scripts/yabook_entregar.py` faz do PR ao passo 5 e para no que falta autorizar.

1. Identifique demanda, issue, branch e PR. Confirme que pertencem ao mesmo
   escopo e retome na primeira etapa pendente. Se o PR já foi integrado e falta
   sincronizar, reutilize o commit integrado.
2. Se falta desenvolvimento, siga [dev](dev.md) até a validação. Prepare os
   commits, publique a branch e abra ou atualize o PR conforme o
   [contrato](artefatos/contratos.md). Reuse o PR existente.
3. Acompanhe os checks com `gh pr checks <n> --watch --fail-fast` num comando
   em segundo plano, sem `sleep` nem espera inicial. PR sem checks disparados, como o só de documentação, segue
   para a integração. Corrija e revalide falhas da mudança. Depois de atualizar
   a branch com a base sem conflito, revalide só as áreas tocadas pelos dois
   lados. No PC, antes do PR e depois dele, rode só os testes da parte alterada,
   sem repetir a suíte inteira, que fica com o CI, no PR ou depois do merge.
   Integre após aprovações e checks aplicáveis, conforme a estratégia
   do [repositório](github/pr-release.md). Respeite proteções e revisões exigidas.
4. Para uma entrega do plugin YABook, espere o workflow `Release do plugin` do
   commit integrado. Com a suíte verde e a versão publicada, rode `do sync remote`
   pelo [fluxo gerenciado](sync.md), que instala só o branch `plugins`, e
   verifique a revisão, a versão e o estado de cada instalação presente. Suíte
   vermelha ou rodando: não instale e informe a etapa pendente. Merge sem mudança
   no pacote não publica nem pede sync. Em falha, repita só a etapa pendente.
5. Confirmado o merge, limpe a worktree e as branches local e remota entregues conforme
   [worktree](git/worktree.md), também na entrega parcial com a issue aberta.

Informe o PR, o resultado dos checks, o commit integrado, o estado de cada
instalação aplicável e a pasta mantida, com o motivo. Se houver um bloqueio externo, identifique a etapa pendente.

"Entregar" (como "sim, entregar a 599") pede a entrega completa, merge incluído.
Uma `Próxima etapa` de entrega diz a ação ("fazer o squash do #688 e sincronizar
o plugin"), sem condicioná-la a uma liberação: o `go` da pessoa a autoriza.
