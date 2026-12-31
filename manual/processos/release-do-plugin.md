# Release do plugin YABook

A branch principal do repositório é a `dev`: os PRs do dia a dia entram nela, e é dela que o
plugin sai. As duas só recebem mudança por PR com as verificações verdes. Instalar e atualizar usam o branch
`plugins`, que traz sempre a última `dev` com a suíte verde.

PR para a `dev` entra por merge commit, que guarda os commits. Levar a `dev` para a `main` não publica o plugin; ela
entra por squash, num commit só. Logo depois, antes de qualquer outro PR, atualize a `dev` com a
`main` por um PR com merge commit. Sem essa atualização, ou com ela por squash, a versão seguinte pode dar conflito.

Cada versão nova é publicada sozinha depois que o PR entra na `dev` e a suíte completa passa. Vale só para este
repositório; a extensão do VS Code tem versão própria e também sai da `dev`, mas a pedido, com
`npm run vscode:release`, depois que a suíte do commit integrado passa.

## Como funciona

1. O PR não escreve a versão do plugin. Os manifestos do Claude (`.claude-plugin/plugin.json`)
   e do Codex (`.codex-plugin/plugin.json`) ficam em `0.0.0` na `dev`; o número real só existe no
   branch `plugins` e na release. Assim, dois PRs abertos da mesma base entram um após o outro
   sem conflito de versão. O CI barra o PR que escreve outro número nesses manifestos.
   A extensão do VS Code continua como antes: o PR que altera o pacote dela sobe a versão em
   `apps/vscode/package.json`. Para conferir antes do push:
   `python3 .github/scripts/versao_do_pacote.py --base origin/dev`.
2. O merge dispara o workflow `Release do plugin`, que roda primeiro a suíte completa e os testes da
   extensão no commit integrado (`suite.yml`). Se algo falhar, nada é publicado, nenhum número é
   gasto e a versão anterior continua valendo. Cada merge tem a própria suíte; uma não cancela a outra.
3. Com a suíte verde, a publicação parte da última release `v<versão>` e olha os commits da `dev`
   desde ela. Termina sem publicar quando o commit já foi publicado, quando uma release já cobre um
   commit mais novo ou quando nada do pacote mudou. Documentação e testes não contam; contam
   `plugins/yabook-memoria/` e o código comum da memória (`memory_runtime/`, `yabook_memory.py`,
   `background.py`, `notices.py`, `stdio_utf8.py`), que o `yabook-memoria` copia.
4. Próximo número: sobe o minor se algum desses commits veio de PR com a etiqueta `feature`, nela
   ou na issue que ele fecha; sem ela, sobe o patch. Como conta todos os commits desde a última
   versão, dois merges próximos que geram uma só publicação continuam certos.
5. Os pacotes `yabook` e `yabook-memoria` são montados no branch `plugins`, que o Claude Code usa
   como marketplace e o atualizador do Codex baixa, com o número nos três manifestos. Depois sai a
   release `v<versão>`, com as notas geradas dos PRs. A montagem falha se o pacote importar módulo
   que não está nele.

Para ver o que a publicação faria no commit atual, sem publicar:

```bash
python3 .github/scripts/publicar_plugin.py --simular
```

O branch `plugins` é gerado. Não o edite nem abra PR para ele.

## Se a suíte falhar depois do merge

O workflow comenta no PR integrado e menciona quem fez o merge; o GitHub entrega o aviso por e-mail e
no aplicativo. O comentário traz o commit e o link da execução. Corrija num PR novo; a publicação
dele leva as duas mudanças. Se a falha foi passageira, use Re-run failed jobs na execução: com a suíte verde, a
publicação segue sozinha.

## Se a publicação falhar

O aviso chega pelo mesmo comentário. A release é a última etapa. Rode o workflow de novo em Actions → Release do plugin → Run
workflow: ele completa o que faltou. Para conferir o conteúdo antes, monte numa pasta nova:

```bash
python3 .github/scripts/publicar_plugin.py --montar <pasta> --versao 0.62.0
claude plugin validate <pasta>
claude plugin validate <pasta>/plugins/yabook-memoria
```

A validação `claude plugin validate --strict` roda no PR e barra o merge quando o pacote é inválido.
