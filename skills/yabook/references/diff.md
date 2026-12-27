# Diff das edições do agente

Use para `$yabook diff [sessao|rodada <n>]`. É consulta: não altera o projeto, Git ou
GitHub; grava só na pasta de sessões de diff.

## Captura

O hook guarda, sem tokens, a versão de cada arquivo antes da primeira edição
do agente na sessão e em cada rodada (trabalho entre duas mensagens da pessoa;
mensagem sem edição não cria rodada):

- `Edit`, `Write`, `MultiEdit` e `apply_patch`: cópia no `PreToolUse`;
- comando de edição (`diff.commands`, padrão `learning.edit_commands`): usa o
  backup identificado pela comparação antes e depois do comando (`diff.backups`, padrão
  `backup/<arquivo>.bak-AAAAMMDD-HHMMSS-<tag>`), sem cópia extra;
- outro comando de shell em repositório Git: retrato do worktree antes e depois
  (índice temporário, sem tocar no índice real nem no stash); `switch`,
  `checkout`, `pull`, `merge`, `reset`, `stash` e afins ficam de fora;
  `diff.shell: false` desliga. Fora do Git, só os casos acima: um script que muda arquivo ali não gera cópia nem aviso.

Se o retrato falha (Git acima de 25 s ou com erro, ou hook cancelado pelo aplicativo), o
comando roda sem cópia: o agente recebe um aviso por rodada e o `hook-stats.jsonl`
registra o evento `diff`. Se só o registro depois do comando falha, ou se o comando
termina com erro, a versão anterior fica guardada e um dos próximos comandos a
registra, na rodada de origem. Se a versão anterior de um arquivo se perde, os
outros são registrados e o aviso cita o que faltou. Comando único que só lê (`ls`, `cat`, `grep`,
`git status` e afins) não tira retrato.

Arquivos do scratchpad temporário do Claude ficam fora da captura.

A cópia mantém a extensão original, para o editor aplicar a mesma linguagem e
encoding. Sessões ficam em `~/.config/yabook/diffs/<projeto>/<sessão>/` e saem
após `diff.retention_days` (padrão 14). `diff.enabled: false` desliga. O manifesto
guarda o nome do chat (`custom-title` ou `ai-title` do histórico do agente).

## Comandos

Rode `scripts/yabook_diff.py` no diretório do projeto. `$yabook diff` usa `open`
(última rodada); `diff sessao` acrescenta `--inteira`; `diff rodada <n>`, `--rodada <n>`.
Valem em `open`, `show`, `blocks` e `explain`; o `.patch` é sempre da sessão:

- `open [--sessao] [--json]`: grava o `.patch` e abre a sessão no VS Code em
  uma aba única pela extensão `yalabs.yabook` (`apps/vscode`); sem ela, abre
  `code --diff` por arquivo alterado (até 8); sem `code`, só lista;
- `sessions`: sessões do projeto, da mais recente;
- `show [--sessao <prefixo>] [--json]`: arquivos alterados, estado e linhas;
- `patch [--sessao] [--saida <arquivo>]`: grava o `.patch` (UTF-8).

## Explain

`$yabook diff explain [arquivo]` explica cada bloco no VS Code:

1. `blocks [--arquivo]` devolve blocos numerados (`b1`...) em JSON;
2. escreva uma ou duas frases por bloco: o porquê e o efeito, sem repetir o
   código; use o contexto da sessão antes de reler fontes;
3. envie `{"b1": "texto"}` por heredoc a `explain [--arquivo]`, que valida os
   ids, grava `explain.json` e abre a sessão com os comentários.

Não crie arquivo para o JSON: o comando é consulta.

Sem `--sessao`, usa a sessão atualizada mais recentemente. Responda com a
lista de arquivos e o caminho do `.patch`; não repita o diff na conversa.
