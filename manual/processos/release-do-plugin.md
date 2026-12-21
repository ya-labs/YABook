# Release do plugin YABook

Cada versão nova é publicada sozinha depois que o PR entra na `main` e a suíte completa passa. Vale só para este
repositório; a extensão do VS Code tem versão própria e continua pelo
`npm run vscode:release`.

## Como funciona

1. O PR que altera o pacote do plugin sobe a versão nos manifestos do Claude
   (`.claude-plugin/plugin.json`) e do Codex (`.codex-plugin/plugin.json`), sempre iguais.
   Correção sobe o patch; função nova ou mudança incompatível sobe o minor enquanto a
   versão for `0.x`. Vale também para `plugins/yabook-memoria/` e para o código comum da
   memória (`memory_runtime/`, `yabook_memory.py`, `background.py`, `stdio_utf8.py`), que o
   `yabook-memoria` copia.
   O CI falha se o PR muda o pacote e a versão não fica maior que a da `main`. O mesmo vale
   para a extensão, em `apps/vscode/package.json`. Documentação e testes não contam. Para
   conferir antes do push: `python3 .github/scripts/versao_do_pacote.py --base origin/main`.
2. O merge dispara o workflow `Release do plugin`, que roda primeiro a suíte completa e os testes da
   extensão no commit integrado (`suite.yml`). Se algo falhar, nada é publicado e a versão anterior
   continua valendo. Cada merge tem a própria suíte; uma não cancela a outra.
3. Com a suíte verde, o workflow compara essa versão com as releases. Se ela já foi
   publicada, ou se já saiu uma mais nova, termina sem fazer nada.
4. Versão nova: os pacotes `yabook` e `yabook-memoria` são montados no branch `plugins`, que o
   Claude Code usa como marketplace, e a release `v<versão>` é criada com as notas geradas dos
   PRs. O `yabook-memoria` não tem versão própria: recebe a do `yabook` na montagem, com a cópia
   do código comum. A montagem falha se o pacote importar módulo que não está nele.

O branch `plugins` é gerado. Não o edite nem abra PR para ele.

## Se a suíte falhar depois do merge

O workflow comenta no PR integrado e menciona quem fez o merge; o GitHub entrega o aviso por e-mail e
no aplicativo. O comentário traz o commit e o link da execução. Corrija num PR novo, que publica a
própria versão. Se a falha foi passageira, use Re-run failed jobs na execução: com a suíte verde, a
publicação segue sozinha.

## Se a publicação falhar

O aviso chega pelo mesmo comentário. A release é a última etapa. Rode o workflow de novo em Actions → Release do plugin → Run
workflow: ele completa o que faltou. Para conferir o conteúdo antes, monte numa pasta nova:

```bash
python3 .github/scripts/publicar_plugin.py --montar <pasta>
claude plugin validate <pasta>
claude plugin validate <pasta>/plugins/yabook-memoria
```

A validação `claude plugin validate --strict` roda no PR como job informativo: a falha
aparece no log, sem barrar o merge.
