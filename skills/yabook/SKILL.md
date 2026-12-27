---
name: yabook
description: Orchestrate the YABook Method through $yabook commands, issue-driven development, planning, GitHub artifacts, documentation, safe execution, and YABook's own traceable memory.
---

# YABook

## Fluxo

- Comandos personalizados: [memória](references/memory.md).
- `do dev ship`: [entrega](references/dev-ship.md), `scripts/yabook_entregar.py`; CI em segundo plano, sem sleep.
- Comandos: referência direta. Aliases/encadeamentos: [roteamento](references/roteamento.md).
  Linguagem natural: [orquestração](references/orquestracao.md).
- Dúvidas: [contexto](references/contexto.md). Projeto: [workspace](references/workspace.md).
  Arquivos ativos prevalecem sobre `cwd`. Aplique e informe `.yabook/AGENTS.md`.
- Responda em português. Adapte ao host.
- Erro próprio ou correção: causa e prevenção (código/hook > contrato >
  memória). Anomalia: confira numa amostra se a causa é sua.

`load` atualiza [contexto mínimo](references/session-minimo.md).

## Economia de contexto

Classes: `C0` instantânea, `C1` mínima, `C2` dirigida, `C3` incremental, `C4` profunda explícita.
Amplie por lacuna, risco, conflito, erro ou pedido e informe o motivo.
Mudou `SKILL.md`: rode `python skills/yabook/tests/check_context_budget.py`
na raiz antes do push.

## Segurança

- Comandos de prévia sem `do` não executam, inclusive em `auto`. Pedido natural
  explícito autoriza seu objetivo; contexto não promove prévia a execução.
- `dev` cria a issue necessária, prepara branch, implementa e valida;
  fora de `auto`, termina antes de commit/PR/merge/release.
- `bypass` dispensa issue/branch só para a ação anexada; não autoriza Git.
- `auto` explícito dispensa `do`, `bypass` e aprovação de checkpoints no objetivo.
  Vale na conversa do projeto atual até outro modo; sem persistir ou transferir.
  Permissões do ambiente continuam válidas.
- Git: leia [mutações](references/git/mutacoes.md) só ao executar; fora de `auto`, merge e push
  em branch protegida exigem pedido.
- Antes de editar, confira status, diffs e último commit. Aplique
  [checkpoint](references/git/checkpoint.md) a trabalho independente.
- Reuse contexto e valide. [Orçamentos](references/ia.md). Saídas até 4.000 caracteres.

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
- Memória: [memory](references/memory.md); [task](references/task.md);
  [metricas](references/metricas.md).
- Planejamento: [índice](references/planejamento/index.md).
- Contexto: [workspace](references/workspace.md), [Git](references/git.md),
  [GitHub](references/github.md), [IA](references/ia.md).

## Execução e saída

- Execute `&` em ordem.
- A outro chat: `[recado]` sem ação, `[junta]` sem pressa, urgente sem token; nunca só "anotei".
- Issue: título objetivo, labels oficiais e `Size` de `1` a `5` no Project.
  `issue package`: descrição estável, sem lista de demandas. Issue/PR sem checklists.
- Branch: `numero-descricao-curta`, criada vinculada por
  `gh issue develop <n> --name <nome> --base <base> --checkout`.
- Commit: `tipo: descrição curta`. Pacotes e ajustes via `bypass` exigem corpo
  com motivo e alteração. Havendo corpo, separe `Mensagem` e `Descrição`;
  sem corpo, só `Mensagem`. Sem validações; registre a exceção de `bypass`.
- PR: título objetivo sem prefixo de tipo, vinculado à issue quando aplicável.
  Merge: pacote usa merge commit; nos demais, método do repositório para a base. Squash: `scripts/yabook_squash.py gh pr merge <n> --squash`.
- Valide os contratos antes de criar issue, branch, commit ou PR; interrompa por
  campo ausente ou inválido, inclusive em `auto`.
- `apk`: prévia de `.yabook/apk.json`; `do apk` copia o APK e limpa os antigos.
- `dev`: `Como testar` e relatório com `O que foi feito`, `Como foi feito`,
  `Por que foi feito assim` e `Observações para revisão`.
- Mostre roteamento inferido ou composto. Sugira commit após editar; em `auto`,
  informe commits realizados ou pendentes.
- `steps` ativo: estado compacto antes de `Próxima etapa`, sem inventar progresso.
  `dev step` executa só a etapa atual.
- Na prévia, a autorização fica fora de `Próxima etapa`; não repita só `do` como continuação. Sem
  caminho seguro, informe revisão pendente sem inventar comando ou autorização.
