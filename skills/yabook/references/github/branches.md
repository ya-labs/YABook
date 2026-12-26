# Branches vinculadas no GitHub

Use para `do branch` e para preparação de branch em `dev`.

Identifique uma única issue. Diante de mais de uma candidata, peça a escolha.

Use:

```text
numero-descricao-curta
```

Crie, vincule e rastreie num comando:

```sh
gh issue develop <numero> --name <nome> --base <base> --checkout
```

O `gh` cria a branch pela API de vínculo da issue, e o hook avança a tarefa.
`gh issue develop <numero> --list` mostra o vínculo. Criar ou publicar apenas
com Git não vincula: se o `gh` falhar, informe e oriente a associação manual
pela seção Development.
