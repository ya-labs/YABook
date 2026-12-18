# Branch e worktree entregues e outra sessão ativa

## Limpar depois do merge

Rode fora da worktree que vai sair, com o caminho dela ou o nome da branch:

```text
python3 <skill>/scripts/yabook_worktree.py --repo-dir <repo> limpar <pasta|branch> [--apply]
python3 <skill>/scripts/yabook_worktree.py --repo-dir <repo> estado
```

- `do dev ship` autoriza limpar a worktree e as branches local e remota da própria entrega. Para as outras,
  mostre o `estado` e peça autorização.
- Entrega feita no checkout principal: passe o nome da branch. Ele volta para a principal atualizada e a
  branch sai; a pasta fica.
- O comando só remove com todos os commits, locais e remotos, em PR integrado na principal, nenhum arquivo
  alterado ou novo, nenhum programa na pasta e nenhuma outra conversa com turno aberto na issue. Na dúvida,
  mantém: informe os `motivos`.
- Arquivo ignorado que não seja cache aparece nos motivos. Olhe o conteúdo e use `--ignorados-conferidos` só
  se puder ser recriado.
- Nunca contorne com `--force`, `branch -D`, `push --delete` ou apagando a pasta.

Depois de um squash, `git diff base...branch` continua listando arquivos já entregues. Para saber se a branch
foi entregue, vale o PR integrado: o commit local é o do PR ou está contido nele. É o que o comando compara.

## Limpar as branches antigas

```text
python3 <skill>/scripts/yabook_worktree.py --repo-dir <repo> entregues [--apply]
```

1. Sem `--apply`, grava em `lista` as branches já entregues e nada é apagado. Mostre as quantidades, o caminho
   da lista e os motivos das mantidas, e peça autorização: a limpeza atinge branches de outras pessoas.
2. Com `--apply`, apaga só o que estava na prévia e não mudou. `main`, `dev`, `plugins` e release, PR aberto e
   branch aberta em alguma pasta ficam.

Toda branch apagada fica em `.git/yabook/branches-apagadas.jsonl`, com os commits e o PR. Para recuperar:
`git fetch origin pull/<pr>/head` e `git branch <nome> <commit>`.

## Conferir se há outra sessão na issue

Pasta antiga, branch e issue ou card "Em andamento" indicam trabalho não concluído, não uma sessão ativa.
Antes de afirmar, rode `yabook_tasks.py conversas --issue dono/repo#n` e diga só o que a `situacao` permite:

| `situacao` | O que dizer |
| --- | --- |
| `em_andamento` | há outra conversa trabalhando agora |
| `parada` | houve conversa recente, sem turno aberto agora |
| `sem_conversa` | não há conversa recente; o trabalho pode estar parado ou já entregue |
| `nao_verificado` | não sei se há outra sessão, com o `motivo` |
