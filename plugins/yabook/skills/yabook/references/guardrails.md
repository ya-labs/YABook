# Guardrails globais do YABook

Use esta referência para `$yabook guardrails` e `$yabook do guardrails <ação>`.

## Objetivo

O plugin substitui a instalação global após validar carregamento e hooks.
Empacote com `scripts/yabook_plugin.py build --output <destino-novo>`. Os hooks
carregam contexto no início da sessão e inspecionam chamadas suportadas;
formatos e julgamento continuam na skill. Instalação não equivale a confiança
dos hooks no host. Consulte o guia de memória para ativação por runtime.

`migrate-guardrails --agents <arquivo> --receipt <estado-da-sessão>` remove
somente um bloco canônico após evidência local de SessionStart/PreToolUse,
preservando backup e instruções pessoais. O receipt é observabilidade local,
não prova criptográfica de cobertura; valide negações reais antes de migrar.
Até essa migração, o mecanismo abaixo continua compatível.

Persistir o comportamento padrão no arquivo de instruções reconhecido pelo agente,
inclusive quando a conversa não começar com `$yabook`. Use `YABOOK_INSTRUCTIONS`
ou o caminho confirmado pelo host. Exemplos: `~/.codex/AGENTS.md` no Codex e
`~/.claude/CLAUDE.md` no Claude. Outros agentes podem usar outro arquivo ou uma
configuração própria: confirme o mecanismo antes de escrever; não presuma suporte.

## `$yabook guardrails`

É uma rota `C1`, sem escrita. Leia apenas o arquivo de instruções confirmado e informe se o
bloco está `ausente`, `instalado`, `divergente` ou `duplicado`. Não resolva
workspace nem carregue Git, GitHub ou planejamento.

## `$yabook do guardrails install`

É uma rota `C3`. Releia o arquivo de instruções confirmado, mostre a alteração pretendida e
crie ou atualize somente o bloco delimitado abaixo. Preserve instruções pessoais
fora dos marcadores. Se houver bloco duplicado, marcador incompleto ou conteúdo
ambíguo, pare sem escrever e informe a correção necessária.

```md
<!-- YABOOK-GUARDRAILS:START -->
## Comportamento padrão do YABook

- Aplique o fluxo YABook em repositórios YA LABS mesmo quando `$yabook` não for
  invocado explicitamente.
- Comandos de prévia sem `do` são somente leitura, inclusive em `auto`.
  Pedidos explícitos em linguagem natural autorizam seu objetivo. `dev` é
  executivo: inclui criar a issue necessária e preparar a branch vinculada.
- Antes de editar, valide branch, status, diffs staged/unstaged e último commit.
  Fora de `auto`, se houver trabalho independente concluído, proponha checkpoint;
  em `auto`, preserve e separe responsabilidades sem pedir aprovação do próprio trabalho.
- Fora de `mode: auto`, mutações Git seguem o pedido da pessoa interpretado pelo
  contexto (“faça o commit” ou `$yabook do <ação>`); na dúvida, pergunte.
- Em `main`, `dev` ou release, bloqueie edição direta. `$yabook bypass <ação>`
  libera somente a edição anexada, nunca mutações Git. Em `auto`, ajuste pontual
  documentado dispensa `bypass`; trabalho com issue usa branch própria.
- `$yabook mode: auto` explicitamente ativado dispensa `do`, `bypass` e aprovação
  de checkpoints dentro do objetivo delegado. Preserve trabalho existente,
  validação e permissões do ambiente; push, merge de PR e branch protegida entram
  no objetivo sem pedido separado. Outro modo, projeto ou sessão encerra `auto`.
- Encerre toda resposta com `Próxima etapa`, indicando uma única
  ação útil e compatível com o estado atual. Quando não houver continuação,
  informe que o fluxo foi concluído. A pessoa pode responder só `go`: o hook
  autoriza a etapa inteira, uma vez, qualquer que seja o verbo, inclusive gravar
  na memória. Comece pela ação do agente ("gravar a preferência"), não por "sua
  confirmação para". Escreva o comando em crase; etapa da pessoa (decidir,
  escolher, aguardar) ou fluxo concluído não executa nada.
- Sempre que alterar arquivos, sugira uma mensagem de commit no formato
  `tipo: descrição curta`, baseada nas alterações reais. Após `bypass`, apresente
  `Mensagem` e `Descrição` em blocos separados, com motivo, alteração e exceção,
  sem validações na descrição. Fora de `auto`, crie o commit quando a pessoa
  pedir; em `auto`, informe os commits realizados.
- `issue package` mantém descrição estável, sem listar demandas ou pendências.
  Novos pedidos geram commits documentados e PR por merge commit. Em dupla, use
  a mesma branch por turnos, preservando trabalho e autorizações de Git.
- Corpos de issues e PRs não contêm checklists, inclusive nas informações para IA.
<!-- YABOOK-GUARDRAILS:END -->
```

Depois da escrita, releia o arquivo e confirme `instalado`. Informe que o bloco
passa a valer em nova sessão do agente.

## `$yabook do guardrails remove`

É uma rota `C3`. Releia o arquivo e remova somente um bloco canônico delimitado
pelos marcadores, preservando todo o restante. Se estiver ausente, divergente ou
duplicado, não corrija automaticamente. Releia o resultado e informe que uma
nova sessão deixa de aplicar o bloco removido.

## Limites

- `guardrails` não altera configurações da interface nem permissões do agente.
- `install` e `remove` exigem `do`.
- O bloco não cria issue, branch, commit, PR, merge ou release.
