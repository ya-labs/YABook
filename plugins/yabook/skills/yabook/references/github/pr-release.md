# Pull Requests, merge e release no GitHub

Use ao criar, atualizar, revisar ou integrar PR e release.

Use um título objetivo e sem prefixo de tipo, corpo baseado no artefato
aprovado e vínculo `Closes #numero`. Valide o
[contrato do PR](../artefatos/contratos.md#validação-antes-de-ações-do) antes
de criar ou atualizar, inclusive em modo auto. Com `gh pr create` ou
`gh pr edit`, passe o título validado em `--title` ao definir o campo.

## Merge de pacote

PR de issue pacote usa merge commit para preservar assuntos, corpos e commits
originais. Resuma assuntos e corpos contra a base, incluindo ambas as pessoas
em dupla, e confira o diff final para excluir entregas revertidas ou removidas.
Registre validações sem checklists. Confira se o repositório
permite essa estratégia antes de integrar; se não permitir, informe e obtenha
uma decisão que preserve os registros, sem trocar por squash silenciosamente.
Em ajuste pontual autorizado sem issue, omita `Closes` e registre a exceção.

## Squash merge

Não use em pacote nem quando o repositório define merge commit para a branch de destino.

```sh
python3 <skill>/scripts/yabook_squash.py gh pr merge <n> --squash [--auto] [--simular]
```

O script põe `Título do PR (#PR)` no assunto e, no corpo, o histórico da branch
contra a base (`- assunto (hash)`). Outras opções seguem para o `gh`.

## Branches de integração

- `main`: estado estável ou publicável.
- Crie `dev` quando começar um ciclo com integração de várias issues.
- `dev` representa o ciclo atual, não uma branch permanente.
- Após release, uma nova `dev` parte da `main`.
- Use `release/x.y.z` quando houver homologação ou ajustes finais.

PR de release usa o título `Publicar versão x.y.z`. A tag aponta para o commit
integrado na branch principal.
