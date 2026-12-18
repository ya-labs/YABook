# Worktree entregue e outra sessão ativa

## Limpar depois do merge

Rode fora da pasta que vai sair, com o caminho dela ou o nome da branch:

```text
python3 <skill>/scripts/yabook_worktree.py --repo-dir <repo> limpar <pasta|branch> [--apply]
python3 <skill>/scripts/yabook_worktree.py --repo-dir <repo> estado
```

- `do dev ship` autoriza limpar a worktree e a branch local da própria entrega. Para as outras, mostre o
  `estado` e peça autorização. A branch remota não é alterada.
- O comando só remove com todos os commits em PR integrado, nenhum arquivo alterado ou novo, nenhum programa
  na pasta e nenhuma outra conversa com turno aberto na issue. Na dúvida, mantém: informe os `motivos`.
- Arquivo ignorado que não seja cache aparece nos motivos. Olhe o conteúdo e use `--ignorados-conferidos` só
  se puder ser recriado.
- Nunca contorne com `--force` ou apagando a pasta.

Depois de um squash, `git diff base...branch` continua listando arquivos já entregues. Para saber se a branch
foi entregue, vale o PR integrado: o commit local é o do PR ou está contido nele. É o que o comando compara.

## Conferir se há outra sessão na issue

Pasta antiga, branch e issue ou card "Em andamento" indicam trabalho não concluído, não uma sessão ativa.
Antes de afirmar, rode `yabook_tasks.py conversas --issue dono/repo#n` e diga só o que a `situacao` permite:

| `situacao` | O que dizer |
| --- | --- |
| `em_andamento` | há outra conversa trabalhando agora |
| `parada` | houve conversa recente, sem turno aberto agora |
| `sem_conversa` | não há conversa recente; o trabalho pode estar parado ou já entregue |
| `nao_verificado` | não sei se há outra sessão, com o `motivo` |
