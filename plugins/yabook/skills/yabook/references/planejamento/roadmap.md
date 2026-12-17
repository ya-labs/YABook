# `$yabook plan roadmap` e `$yabook do plan roadmap`

Com planejamento aprovado, proponha milestones, épicos, encaixe das issues,
dependências, próximo bloco acionável, labels, Project, status e `Size`.

Comece por metadados de issues abertas, milestones e épicos do repositório. Leia
corpos somente quando houver dúvida de equivalência. Não detalhe o backlog
inteiro nem materialize hipóteses com decisões essenciais abertas.

Com `do plan roadmap`:

1. releia proposta e estado atual;
2. atualize equivalentes antes de criar;
3. crie milestones e épicos necessários;
4. vincule tarefas por sub-issues nativas ou fallback textual bilateral;
5. aplique Project, status, labels, responsável e `Size`; crie ou reaproveite
   o épico do ciclo no Tasks e ponha sob ele (`--pai`) as tarefas das issues e
   a tarefa de planejamento, que não é épico;
6. crie somente o próximo bloco acionável;
7. confirme campos e vínculos.

A execução deve ser idempotente. Pare somente o item sem equivalência segura.
