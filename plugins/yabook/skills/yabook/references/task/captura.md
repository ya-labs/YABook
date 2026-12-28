# YABook Tasks: captura e histórico

Leia em `task capture`, `task retroativo`, ao trocar a tarefa ativa da sessão e
ao tratar janelas do hook, sincronização ou ações do quadro.

## Captura da conversa

`task capture [assunto]` registra o que a conversa tratou, a partir dela (ou do
resumo), da base confidencial, das issues e das tarefas. Lote JSON no scratchpad:

- `itens`: um por tarefa, projeto, demanda, especificação ou issue. Em item novo,
  inclua `tipo`, `titulo`, `descricao` (use o
  [contrato da descrição](contratos.md#contrato-da-descrição))
  e `size` (inteiro de 1 a 5, da issue ou estimado). Inclua, quando
  couber, códigos, `issue`, `nivel`, `pai` (chave ou id), `pessoal` só quando a pessoa
  disser, `assunto`, `assuntos_secundarios` (lista), `tipo_trabalho`, `estado` (papel ou coluna conforme a fase), `prazo`,
  `proximo_passo`, `relatorio_conclusao` (entrega final em Markdown), `registro`
  (histórico do que já foi feito), `complemento` (detalhe
  confidencial, só onde há base) e `chave` local.
- `perguntas` (`texto`, `sobre`), `ativa` (chave) e `horas` (`tarefa`, `data`,
  `obs` opcional). Em `horas`, use `inicio` e `fim` se a pessoa informar
  o horário. Use o campo `horas` se ela informar só a duração.

Sem `--apply`, devolve a prévia. A captura casa por `id`, issue, código ou título
e aceita atualizações parciais de tarefas existentes. A prévia e a aplicação
recusam o lote se um item novo estiver sem descrição no contrato ou Size válido. Termo da
lista local também recusa o lote indicando o campo. `automatic` aplica
com `--apply`; `manual` aplica após `do task capture` com o `approval_hash`. A
aplicação torna `ativa` a tarefa da sessão.

Anotações e anexos são gravados por comandos próprios. Ao concluir uma captura
que trouxe uma informação relevante ou um arquivo, confira os materiais já
registrados na tarefa e use `task anotacao` ou `task anexar` conforme a
política. Em `automatic`, faça isso ao identificar a informação, inclusive
durante o trabalho entre as mensagens, e mencione o que foi registrado.

## Captura e histórico

O plugin já registra os hooks do Claude Code e do Codex; não registre a
captura também na configuração global do host, ou ela roda duas vezes.

- `SessionStart` faz pull curto e entrega tarefa sugerida, perguntas e prazos.
  Ações do quadro não entram no aviso: consulte com `task events --pending`.
  Confirme a tarefa uma vez e rode `start`.
- Antes de trabalhar ou mudar de assunto identificável, rode `task start` na tarefa
  do chamado/issue; reuse a confirmação inicial e pergunte só se ambíguo. Trabalho
  geral fica no épico. `edit` numa tarefa abaixo da ativa troca a ativa sozinho;
  em tarefa sem relação, não troca. Não reconstrua horas por eventos ou tamanho.
- Após a escolha inicial, pedido direto com uma referência inequívoca (código,
  `@n`, `dono/repo#n`, `issue #n`) troca a tarefa antes da janela; várias
  referências ou tarefa inexistente/encerrada suspendem a marca. Menção incidental
  e consulta administrativa não trocam. Sessões são isoladas.
- `UserPromptSubmit` marca a janela de 30 min da tarefa da sessão em
  `horas/AAAA-MM-<maquina>.jsonl`, sem rede; comandos administrativos (`task
  review`, `commit msg`) não geram janela.
  Cada nova marca grava a duração em minutos. Registros antigos sem duração
  valem 15 minutos, inclusive os pendentes de atribuição.
- Antes da primeira escolha, o hook guarda as janelas elegíveis em
  `local/sessoes/<sessão>.json`. As janelas do mesmo dia local são atribuídas
  à primeira tarefa da sessão por `start`, `add` ou `capture --apply` com
  `ativa`. Um novo `add` com tarefa já escolhida deixa a sessão na tarefa atual.
  O agente informa a tarefa, a quantidade e o intervalo das janelas atribuídas.
  Na Ficha, elas aparecem como **Capturado** e podem ser movidas ou desconsideradas.
- Na política `manual`, mostre as janelas e a tarefa da prévia. Aplique com o
  hash da prévia só após `do task retroativo`. O destino continua sendo a primeira
  tarefa, mesmo se a sessão trocar de foco.
- As janelas de dias anteriores ficam guardadas por 7 dias. A pessoa as resolve no
  painel Agora da extensão: escolhe a tarefa, que recebe cada janela no seu dia, ou
  não conta as horas. Pela CLI: `task retroativo --sessao <s>` com `--tarefa <id>` ou
  `--descartar`, só a pedido; sem `--apply`, é a prévia.
  Para desabilitar a captura retroativa, configure `tasks.retroativo: false`.
- A CLI e o quadro agendam sincronização em segundo plano após salvar. O hook
  `Stop` também agenda o envio da atividade capturada. O quadro busca mudanças
  remotas ao abrir e indica se a alteração está salva neste PC, em envio ou
  sincronizada. Falhas de rede são repetidas com intervalo crescente. O card
  alterado em duas máquinas é juntado sozinho; só o mesmo campo com valores
  diferentes vira revisão pendente, com o nome do arquivo e os commits locais
  preservados. Para manter
  apenas sincronização manual, use `tasks.sync_automatico: false`.
- Com a fila ativa, só o processo separado grava no Git dos cards. A sincronização
  remove um `index.lock` com mais de 10 minutos se não houver Git rodando. Espera
  acima de 1 hora vira aviso à pessoa no início da sessão.
- Para sincronizar também sem uso do PC, com memória e Docs: [PCs iguais](pcs.md).
- Salvar no site grava pela mesma biblioteca, com commit. A ação do quadro fica em
  `task events --pending` até `analyze`; consulte quando importar para o pedido.
  Ações do agente já entram analisadas.

No fim de um trabalho, `lote` aplica várias ações numa chamada, com tudo ou nada na conferência; recebe por `--input` ou pela entrada padrão `[{"acao":"registrar","card":"@5","texto":"..."}]`, com as ações `mover`, `editar`, `proximo-passo`, `registrar`, `anotar`, `concluir`, `lembrete` e `capturar`.
