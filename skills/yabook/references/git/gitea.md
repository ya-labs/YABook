# Fluxo de issues e PRs no Gitea

Use o login já cadastrado no `tea` e confirme que ele corresponde ao remoto
`origin`. Para `do issue` e `do issue package`, use `tea issues create`
com título, etiquetas e `--description-file` no contrato deste documento.
Use a URL completa da issue como referência do Tasks, incluindo o servidor.
Após criar a issue, confirme o vínculo que o hook informou.

Para `do branch`, crie a branch `n-descricao` sobre a base aprovada pelo
repositório. O PR deve incluir `Closes #n`. Use `tea pulls create` para abrir
o PR e `tea pulls merge` para integrar após conferir as revisões e os checks
exigidos pelo repositório. O fluxo não exige GitHub Project no Gitea.

Use `task issue --ref <URL> --gitea-size 2 --gitea-estado andamento`
para aplicar etiquetas de escopo exclusivo e trazer o Size para o Tasks.
Sem mapeamento do quadro, ou com servidor anterior à 28.0.0, o estado usa só as
etiquetas.

## Quadro

O mapeamento tem o `id` inteiro do projeto e `colunas`, que liga os estados
`backlog`, `andamento`, `testes` e `concluido` aos IDs das colunas. Configure em
`tasks.espelho.gitea`, em `~/.config/yabook/config.json`; vale para `task issue`
e para o espelhamento automático, que inclui a issue nova em `backlog`:

```json
{"https://gitea.exemplo/Org": {"id": 3, "colunas": {"backlog": 5, "andamento": 6, "testes": 7, "concluido": 8}}}
```

- **URL da organização:** quadro da organização, usado por todos os repositórios dela.
- **URL do repositório:** quadro do próprio repositório; vence o da organização.
  Com `"organizacao": true`, aponta para um quadro da organização.

A seção `gitea` de `.yabook/issue-project.json` aceita o mesmo mapeamento, vence
os dois e vale só para `task issue`.
