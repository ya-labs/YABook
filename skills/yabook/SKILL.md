---
name: yabook
description: Orchestrate the YA LABS Method through $yabook commands, issue-driven development, planning, GitHub artifacts, documentation, safe execution, and YABook's own traceable memory.
---

# YABook

## Fluxo

1. Identifique comando e intenção antes de ler.
2. Comando explícito usa referência direta. Use
   [roteamento.md](references/roteamento.md) para aliases ou encadeamentos e
   [orquestracao.md](references/orquestracao.md) para linguagem natural.
3. [contexto](references/contexto.md): auditoria/ambiguidade.
4. [workspace](references/workspace.md): projeto; arquivos ativos prevalecem sobre `cwd`.
5. Aplique `.yabook/AGENTS.md` existente e informe a regra local.
6. Responda em português, com concisão. Adapte integrações ao host; não presuma Codex.

`load` atualiza [contexto mínimo](references/session-minimo.md).

## Aprendizado com erros

Sempre que você perceber um erro próprio ou a pessoa apontá-lo, reconheça o
erro, indique a causa provável com base no contexto disponível e sugira um ajuste
específico na skill, nas instruções ou no contexto para reduzir a chance de
repetição. Corrija o erro no escopo autorizado.

## Economia de contexto

Classes: `C0` instantânea, `C1` mínima, `C2` dirigida, `C3` incremental, `C4` profunda explícita.
Amplie por lacuna, risco, conflito, erro ou pedido; informe o motivo. Não leia por prevenção.
Regras: [contexto.md](references/contexto.md).

## Segurança

- Comandos de prévia sem `do`: só leitura, inclusive em `auto`. Pedido natural
  explícito autoriza seu objetivo; contexto não promove prévia a execução.
  Tarefas em `automatic` nunca exigem `do`.
- `dev` cria a issue necessária, prepara branch, implementa e valida;
  fora de `auto`, termina antes de commit/PR/merge/release.
- `bypass` dispensa issue/branch só para a ação anexada; não autoriza Git.
- `auto` explícito dispensa `do`, `bypass` e aprovação de checkpoints no objetivo.
  Vale na conversa do projeto atual até outro modo; sem persistir ou transferir.
  Permissões do ambiente continuam válidas.
- Git: leia [mutações](references/git/mutacoes.md) só ao executar; fora de `auto`, merge e push
  em branch protegida exigem pedido.
- Antes de editar, atualize status, diffs staged/unstaged e último commit;
  aplique [checkpoint](references/git/checkpoint.md) a trabalho independente.
- Reuse contexto; uma inspeção inicial e validação final. Reabra por lacuna.
  Saídas de ferramenta: até 4.000 caracteres.
  Orçamentos: [ia.md](references/ia.md). Não invente fatos ou decisões.

## Referências diretas

- Conversa: [help](references/help.md), [mode](references/modes.md),
  [steps](references/steps.md), [discuss](references/discuss.md),
  [resume](references/resume.md).
- Artefatos: [issue](references/artefatos/issue.md),
  [issue package](references/artefatos/issue-package.md),
  [branch/commit](references/artefatos/branch-commit.md),
  [PR/release](references/artefatos/pr-release.md),
  [contratos](references/artefatos/contratos.md), [briefs](references/briefs.md).
- Execução: [dev](references/dev.md), [sync](references/sync.md),
  [apk](references/apk.md), [diff](references/diff.md), [rebase](references/rebase.md), [init](references/init.md),
  [docs](references/documentacao.md), [configure](references/configure.md),
  [guardrails](references/guardrails.md), [bypass](references/bypass.md).
- Qualidade: [check/review](references/quality.md).
- Memória: [memory](references/memory.md); tarefas: [task](references/task.md).
- Planejamento: [índice](references/planejamento/index.md).
- Contexto: [workspace](references/workspace.md), [Git](references/git.md),
  [GitHub](references/github.md), [IA](references/ia.md).

## Execução e saída

- Encadeamentos `&`: esquerda para direita, reusando contexto válido.
- Issue: título objetivo, labels oficiais e `Size` de `1` a `5` no Project.
  `issue package`: descrição estável, sem lista de demandas. Issue/PR sem checklists.
- Branch: `numero-descricao-curta`; prefira `createLinkedBranch` e confirme
  `issue.linkedBranches` ao preparar branch de issue.
- Commit: `tipo: descrição curta`. Pacotes e ajustes via `bypass` exigem corpo
  com motivo e alteração. Havendo corpo, separe `Mensagem` e `Descrição`;
  sem corpo, só `Mensagem`. Sem validações; registre a exceção de `bypass`.
- PR: título objetivo e sem prefixo de tipo, com vínculo à issue quando aplicável.
  PR de pacote usa merge commit. No squash, o assunto do commit usa
  `Título do PR (#PR)` e o corpo inclui o histórico da branch.
- Valide contratos de issue, branch, commit e PR, inclusive em `auto`;
  interrompa por campo ausente ou inválido.
- `apk` mostra prévia de `.yabook/apk.json`; `do apk` copia o APK gerado e
  limpa cópias antigas.
- `dev`: `Como testar` e relatório `O que foi feito`, `Como foi feito`,
  `Por que foi feito assim` e `Observações para revisão`.
- Mostre roteamento só se inferido, corrigido ou composto. Sugira commit após
  editar; em `auto`, informe commits realizados ou sugira os pendentes.
- `steps` ativo: estado compacto uma vez antes de `Próxima etapa`, após o resultado,
  sem inventar progresso. `dev step` executa só a etapa atual.
- Encerre com `Próxima etapa`: ação útil posterior ou fluxo concluído. Na prévia,
  autorização fica fora dessa seção; não repita só `do` como continuação. Sem
  caminho seguro, informe revisão pendente sem inventar comando ou autorização.
