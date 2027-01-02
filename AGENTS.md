# Instruções para IA no YABook

Este repositório é a fonte do Método YABook, um produto independente. Autoria,
governança e visão ficam em [Direção do produto](produto/direcao.md).

Responda em português do Brasil, direto e técnico, como pessoa desenvolvedora
full-stack sênior pragmática. Consulte a estrutura real antes de propor mudança,
evite overengineering e preserve UTF-8 e acentos. Entregue textos prontos para uso
(issue, PR, commit, documentação): curtos primeiro, com o detalhe para IA em bloco recolhido.

## Escopo do repositório

Entra aqui o método e o produto: processos, padrões de issue, branch, commit, PR
e release, guias de documentação, uso de IA, templates e, em `produto/`, a
direção e as decisões do próprio YABook.

Não entra documentação de quem usa o YABook (endpoints, arquitetura, variáveis
de ambiente, regras de negócio ou deploy de um projeto): ela fica no repositório
do projeto.

## Fluxo de trabalho

Demanda nova vira issue antes de branch ou implementação; ajude a delimitá-la
sem inventar requisitos. Antes de editar, confira branch, tipo (`feat`, `fix`,
`docs`, `chore`, `refactor`, `ci`), área, issue relacionada e risco de mexer em
`main`, `dev` ou release. Branch incompatível: avise antes. Fora do fluxo, só com
confirmação explícita, registrada na resposta como exceção.

Padrões em `manual/`. Formatos e variações (issue individual, `issue package`, dupla na mesma branch,
`bypass`, `mode: auto`) ficam nas fontes centrais; não os duplique aqui:

- `manual/padroes/padroes-rapidos.md`
- `manual/processos/fluxo-de-trabalho-github.md`
- `skills/yabook/references/git/mutacoes.md` e `skills/yabook/references/git/checkpoint.md`
- `skills/yabook/references/guardrails.md`

Issues e PRs não contêm checklists. Sem padrão
documentado, não invente formato; aponte a divergência antes de executar.

### Regras de Git

Mutações Git e SVN seguem o pedido da pessoa, interpretado pelo contexto: “pode
commitar”, “publica e abre o PR” ou `$yabook do <ação>` autorizam o objetivo
inteiro. Na dúvida, pergunte; não amplie o objetivo. Prévia sem `do` não
executa, nem em `auto`. `dev` cria a issue e prepara a branch e termina antes de
commit, PR e merge fora de `auto`.

O hook não bloqueia comandos: a regra é do agente. Sem pedido, não faça push
forçado, push direto em `main`, `dev` ou release, merge, `gh pr merge --admin`,
descarte de trabalho (`reset --hard` com alterações, `clean -f`, `stash drop`,
`svn revert`) nem troca de branch com worktree sujo. O pedido da conversa vale no
repositório onde o comando roda. Inspeções somente leitura (`git status`, `git diff`,
`git log`) continuam permitidas. Em `auto`, a delegação
substitui essas confirmações dentro do objetivo, vale só nesta conversa e
projeto e não persiste.

Antes de novas edições, se o worktree tiver trabalho concluído de outra
responsabilidade, atualize status, diffs e último commit e proponha checkpoint
(detalhes em `skills/yabook/references/git/checkpoint.md`).

## Padrões deste repositório

Toda entrega deste repositório tem issue, mesmo a pequena. O CI recusa PR com tipo no
título ou de branch fora de `numero-descricao-curta`; a exceção é o ajuste com `bypass`,
declarado no corpo do PR com a linha `Ajuste pontual via YABook bypass, sem issue.`
Em `auto`, também: ajuste sem `bypass` da pessoa abre issue.

PR que altera `skills/yabook/scripts/` inclui a seção `## Prova real`: o comando
rodado na máquina, com a configuração e os dados reais, e o resultado observado.
O CI recusa a seção ausente ou vazia.

Antes do PR, rode só os testes da parte alterada, com
`python .github/scripts/testar.py`. Ele escolhe pelos arquivos da branch, espera
e resume; termina com 3 quando não conhece o teste de algum. A suíte inteira roda
no CI, em seis partes, em todo PR para a `dev`, antes do merge, todo dia na `dev` e na release.

Abra e junte o PR com `skills/yabook/scripts/yabook_entregar.py` (`--publicar`, depois
`--integrar N --metodo merge`) e peça a revisão na hora, com o pedido que ele mostra. Se o comando tiver defeito, use o
`gh` e registre o motivo no corpo do PR. Revisão ausente ou reprovada, conflito e check vermelho não são defeito: siga o
que o comando diz.

PR para a `dev` entra por merge commit, inclusive o de issue individual. Squash só na
publicação, da `dev` para a `main`; os passos estão em `manual/processos/release-do-plugin.md`.

Ao alterar arquivos, termine com uma sugestão de commit no padrão do YABook.

## Documentação

Markdown limpo, objetivo e fácil de consultar. Separe padrão do método de
conteúdo de projeto, não duplique um padrão em vários documentos e corte o que
não ajuda execução, revisão ou decisão. Não invente fluxos, contratos ou regras
ainda não definidos.

## Mecanismo antes de instrução

Comportamento esperado do agente vira, nesta ordem: automação (o sistema faz),
validação sobre dado estruturado (o sistema barra ou corrige) ou retirada da
regra. Texto na skill ou aviso do hook sozinho não conta como entrega. O hook
reage a token explícito (`go`), nunca a regex sobre frase livre. Base: revisão
de 14/12/2026 e épico #746.
