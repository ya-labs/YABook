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
Em servidores que expõem a API de Projetos, inclua a seção `gitea` em
`.yabook/issue-project.json` com `id` inteiro do projeto e `colunas` mapeando
os estados `backlog`, `andamento`, `testes` e `concluido` aos IDs das colunas.
Sem a seção ou com servidor anterior à 28.0.0, o estado usa as etiquetas.
Para mover o cartão também no espelhamento automático do Tasks, configure o mesmo
mapeamento em `tasks.espelho.gitea`, com a URL base do repositório como chave.
