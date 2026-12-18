# Release do plugin YABook

Cada versão nova é publicada sozinha quando o PR entra na `main`. Vale só para este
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
2. O workflow `Release do plugin` compara essa versão com as releases. Se ela já foi
   publicada, termina sem fazer nada.
3. Versão nova: os pacotes `yabook` e `yabook-memoria` são montados no branch `plugins`, que o
   Claude Code usa como marketplace, e a release `v<versão>` é criada com as notas geradas dos
   PRs. O `yabook-memoria` não tem versão própria: recebe a do `yabook` na montagem, com a cópia
   do código comum. A montagem falha se o pacote importar módulo que não está nele.

O branch `plugins` é gerado. Não o edite nem abra PR para ele.

## Se a publicação falhar

A release é a última etapa. Rode o workflow de novo em Actions → Release do plugin → Run
workflow: ele completa o que faltou. Para conferir o conteúdo antes, monte numa pasta nova:

```bash
python3 .github/scripts/publicar_plugin.py --montar <pasta>
claude plugin validate <pasta>
claude plugin validate <pasta>/plugins/yabook-memoria
```

A validação `claude plugin validate --strict` roda no CI como job informativo: hoje
apenas aponta que `plugin.json` não declara `network.hosts`.
