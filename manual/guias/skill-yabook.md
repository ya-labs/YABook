# YABook Skill

Este documento explica como a skill YABook funciona por dentro e como cada comando deve atuar.

O YABook Handbook continua sendo a fonte normativa. A YABook Skill é o
orquestrador inteligente do Método YABook para agentes de IA.

## Objetivo

A skill YABook existe para reduzir orientação repetida ao agente.

Ela deve ajudar a IA a:

- carregar o Método YABook na conversa atual;
- diagnosticar onde um projeto está e recomendar o próximo passo;
- planejar versões por entrevista e discutir mudanças de escopo;
- consolidar planejamento e estruturar roadmap;
- criar ou sugerir issues, branches, commits, PRs e releases;
- classificar issues com labels e `Size`;
- validar se uma tarefa segue o YABook;
- inicializar um repositório no Método YABook;
- decidir onde documentar uma informação.

## Arquitetura

A skill fica em:

```text
skills/yabook/
```

Arquivos principais:

| Arquivo | Função |
| --- | --- |
| `SKILL.md` | Roteador semântico enxuto, segurança central e regras de saída. |
| `agents/openai.yaml` | Metadados para agentes que usam manifesto YAML. |
| `references/roteamento.md` | Gramática, aliases e comandos encadeados. |
| `references/contexto.md` | Matriz de dependências e limites de descoberta por comando. |
| `references/bypass.md` | Contrato mínimo da exceção para branch incompatível. |
| `references/artefatos/` | Formatos textuais separados para issue, branch, commit, PR e release. |
| `references/briefs.md` | Contrato dos briefs reutilizáveis de issue, planejamento e PR. |
| `references/github.md` | Índice curto para issues/Projects, branches e PR/release. |
| `references/git.md` | Índice curto para leitura, checkpoint e mutações Git. |
| `references/help.md` | Índice geral e roteamento do help contextual. |
| `references/documentacao.md` | Regras para estrutura documental, Markdown, poda e templates mínimos. |
| `references/dev.md` | Desenvolvimento orientado pela issue e autorização limitada de implementação. |
| `references/modes.md` | Índice dos modos de colaboração. |
| `references/ia.md` | Contrato operacional para IA e uso econômico de contexto. |
| `references/init.md` | Comportamento esperado do `$yabook init`. |
| `references/orquestracao.md` | Interpretação de intenção, correção de comandos e limites de autonomia. |
| `references/discuss.md` | Discussões gerais antes de planejar ou executar mudanças. |
| `references/resume.md` | Repasse neutro do recorte temático atual para outro chat. |
| `references/planejamento/` | Referências separadas para diagnóstico, entrevista, status, revisão, roadmap e persistência. |
| `references/steps.md` | Checklist básico; replanejamento é carregado sob demanda. |
| `references/task.md` | Núcleo do YABook Tasks; os complementos em `references/task/` são lidos por assunto. |
| `references/session-minimo.md` | Contexto mínimo coletado pelo `$yabook load`. |
| `references/sync.md` | Comparação e sincronização da skill instalada. |
| `references/apk.md` | Contrato de prévia e preparação rastreável de APKs Android. |
| `references/help/comandos/` | Uma página por comando, escrita para pessoas: o que faz, quando usar, se altera algo, sintaxe, exemplos e relacionados. |
| `references/diff.md` | Captura da versão anterior pelo hook e consulta das alterações do agente na sessão. |
| `references/configure.md` | Entrevista e contrato da configuração local `.yabook/AGENTS.md`. |
| `references/guardrails.md` | Contrato do comportamento global do YABook no perfil Codex. |

## Fluxo de execução

Quando a pessoa usuária invoca `$yabook`, o agente deve:

1. Ler `skills/yabook/SKILL.md`.
2. Identificar o comando, alias ou intenção; consultar `roteamento.md` somente
   para aliases, encadeamentos ou dúvida de gramática.
3. Ler diretamente a referência indicada para a rota.
4. Consultar `references/contexto.md` apenas para ambiguidade, auditoria ou
   revisão do carregamento.
5. Resolver workspace, `AGENTS.md`, `.yabook/AGENTS.md` e estado somente quando o comando depender deles.
6. Aplicar o padrão YABook ou apontar divergência.
7. Entregar o artefato pronto, a ação executada ou a checagem objetiva.

Quando a entrada for uma intenção em linguagem natural, a skill seleciona os
comandos necessários, executa leituras seguras até uma decisão ou escrita e
explica no início qualquer roteamento inferido, corrigido ou composto.

O usuário continua responsável por produto, escopo, prioridades e decisões. A
skill recomenda e facilita o trabalho, mas não infere `do`.

O agente não deve carregar todo o YABook para qualquer comando. Comandos
explícitos conhecidos seguem direto para sua referência; `roteamento.md` é
necessário somente para aliases, encadeamentos ou dúvida de gramática.

Referências amplas de Git, GitHub, help, modos e steps funcionam como índices.
Depois de identificar a capacidade, o agente carrega somente a subreferência
necessária. Testes de orçamento usam saída resumida por padrão; `--verbose`
exibe os detalhes por rota.

A auditoria estática mede arquivos previstos. A auditoria de execução recebe um
relatório observado e valida referências, comandos, caracteres retornados,
rodadas e fatos redescobertos. Cada saída de ferramenta tem limite padrão de
4.000 caracteres.

Toda resposta YABook termina com uma única `Próxima etapa`. Quando o objetivo
estiver encerrado, a seção informa que o fluxo foi concluído. Em prévias de
artefato sem `do`, a seção não deve apenas repetir o comando de autorização:
essa autorização é informada junto do resultado, enquanto a próxima etapa
orienta o que acontece após a materialização, como revisão, merge após
aprovação ou continuidade em outra issue.

## Contexto local

Para comandos que dependem do trabalho atual, o agente deve conferir:

- conversa atual;
- `AGENTS.md` local;
- `.yabook/AGENTS.md`, quando existir;
- branch atual;
- issue inferida pela branch, quando houver;
- `git status --short --branch`;
- `git diff --stat`;
- `git diff`, quando necessário.

### Configuração local por repositório

`$yabook configure` entrevista a pessoa e propõe comandos e fluxos específicos
do projeto sem escrever. `$yabook do configure` materializa a proposta confirmada
em `.yabook/AGENTS.md`. O arquivo pode documentar sintaxe, pré-condições,
comportamento sem/com `do`, validações, APKs, builds, ambientes e entregas.

Ele é carregado apenas em rotas que dependem do repositório; `help`, `mode`,
`steps`, `step` e `discuss` não o carregam por prevenção. A precedência é regras
globais do YABook e do ambiente, `AGENTS.md` do projeto e, por último,
`.yabook/AGENTS.md`. Portanto, a configuração local adapta o método, mas nunca
remove `do`, autoriza Git/GitHub implicitamente ou altera proteções de branch,
commit, PR, merge ou release.

### Guardrails globais do Codex

`$yabook guardrails` audita o comportamento padrão do YABook no
`~/.codex/AGENTS.md`. Com `do guardrails install|remove`, a skill altera somente
o bloco marcado, preserva instruções pessoais e informa que a mudança vale em
nova sessão. O bloco aplica checkpoint, `do`/`bypass`, `Próxima etapa` e sugestão
de commit mesmo sem invocação explícita de `$yabook`.

Para comandos que criam ou alteram GitHub, o agente também deve conferir, quando a ferramenta estiver disponível:

- issue relacionada;
- labels existentes;
- GitHub Project;
- campo `Size`;
- PRs abertos;
- destino do PR ou merge.

## Segurança dos comandos

As regras de autorização desta seção valem fora de `mode: auto`; o hook do
plugin não bloqueia comandos, elas são do agente. Ativado
explicitamente, `auto` autoriza o objetivo delegado sem exigir `do`, `bypass` ou
aprovação de checkpoints; preserva trabalho existente e permissões do ambiente.
Push, merge de PR e branch protegida entram no objetivo sem pedido separado.

A exigência de `do` vale para solicitações que usam a gramática `$yabook` e,
globalmente, para qualquer mutação Git em projetos que usam o YABook. `$yabook dev` é a
exceção documentada para preparar e implementar a issue atual. Pedidos comuns em
linguagem natural seguem o fluxo normal do agente apenas para outras ações.

Dentro da gramática YABook, a skill só pode alterar estado quando o comando
começar com `$yabook do`, usar um alias documentado como `$yabook create` ou
usar `$yabook dev` dentro de seu escopo.

A regra global inclui mutações Git locais e remotas. Sem `do`, a skill pode inspecionar
status, diff, histórico, branch e remotes, mas não pode trocar branch, preparar
arquivos, criar commits, alterar histórico, usar stash, criar tags, buscar,
integrar ou enviar alterações.

Mesmo com `do`, cada ação precisa estar explicitamente solicitada. Autorizar
commit isolado não autoriza push. Autorizar PR permite enviar somente sua branch
de origem e não autoriza outras branches, tags ou merge.

Antes de novas edições, a skill avalia se o worktree contém um bloco concluído
de outra responsabilidade. Quando houver um checkpoint coerente, pausa e mostra
o commit proposto.

Essa decisão exige uma leitura atualizada de status, diff staged e unstaged e
último commit. A skill não pode interromper usando somente cache da conversa ou
resultado de turno anterior.

`$yabook do` sem complemento autoriza apenas uma ação contextual pendente e
inequívoca. `$yabook continue` rejeita um checkpoint opcional. Depois da escolha,
a skill retoma a solicitação original com seus pré-requisitos mínimos já
autorizados, sem confirmações redundantes.

Comandos como `$yabook init`, `$yabook diagnose`, `$yabook plan`, `$yabook issue`, `$yabook pr`, `$yabook branch name` e `$yabook commit message` apenas inspecionam, conversam ou produzem propostas.

Se a pessoa pedir apenas o artefato textual, entregue o texto pronto para uso. Se ela quiser ação real no GitHub, oriente a usar `$yabook do`.

Em `main`, `dev`, release ou branch incompatível, pedidos diretos devem gerar um
bloqueio. Confirmação comum não basta. `$yabook bypass <ação>` autoriza somente
a ação anexada fora do fluxo de issue/branch; não substitui comandos `do`.

Para ajuste pontual que caiba em um commit compreensível e validável, recomende
`bypass`, considerando impacto e acompanhamento. Após implementar, sugira sempre
mensagem e descrição em blocos separados, com motivo, alteração e exceção.
`do commit` conclui o ajuste sem exigir issue de novo. Em `auto`, dispense `bypass`.

`$yabook issue package` prepara uma issue de descrição estável, sem listar
demandas ou copiar pontos de documentos. `do issue package` cria o pacote. Novos
pedidos não exigem atualizar a issue; as entregas ficam nos commits documentados
e no resumo do PR, que usa merge commit. Em dupla, use a mesma branch por turnos.
Corpos de issues e PRs não contêm checklists, inclusive nas informações para IA.
Consulte o [fluxo](../processos/fluxo-de-trabalho-github.md) e os
[padrões](../padroes/padroes-rapidos.md) como fontes centrais.

## Comandos

| Comando | Como atua |
| --- | --- |
| `$yabook help [tópico ou objetivo]` | Lista comandos, explica uma família ou recomenda um fluxo por intenção. |
| `$yabook load` | Atualiza workspace, branch, remote e regras locais da conversa. |
| `$yabook init` | Analisa como inicializar ou adaptar o repositório, sem alterar estado. |
| `$yabook diagnose` | Faz diagnóstico progressivo com metadados antes de corpos completos. |
| `$yabook diagnose full` | Amplia explicitamente a auditoria com filtros e lotes resumidos. |
| `$yabook plan start <versão>` | Inicia entrevista colaborativa para uma versão. |
| `$yabook discuss <tema>` | Discute uma ideia, decisão ou mudança sem alterar estado. |
| `$yabook plan status` | Avalia maturidade e decisões abertas do planejamento. |
| `$yabook plan next` | Recomenda uma única próxima ação. |
| `$yabook plan roadmap` | Propõe milestones, épicos e próximo bloco. |
| `$yabook plan review` | Revisa o planejamento contra o YABook. |
| `$yabook steps start` | Cria um checklist para acompanhar uma sequência na conversa. |
| `$yabook steps` | Mostra o checklist ativo. |
| `$yabook step` | Detalha somente a etapa atual do checklist. |
| `$yabook resume` | Resume o último recorte temático ativo para encaminhar a outro chat. |
| `$yabook resume até "<marco>"` | Resume desde o marco informado até o momento atual. |
| `$yabook steps done <número>` | Marca uma etapa como concluída. |
| `$yabook steps cancel` | Encerra o acompanhamento. |
| `$yabook mode[: ]<modo>` | Define ou aplica um modo de colaboração. |
| `$yabook def mode <modo> for <área>` | Define modo de colaboração por área do projeto. |
| `$yabook bypass <ação>` | Autoriza uma ação direta fora do fluxo nesta solicitação. |
| `$yabook sync [local|remote]` | Compara a instalação com a origem sem alterar arquivos. |
| `$yabook apk` | Valida a configuração e mostra a prévia do APK sem executar build nem alterar arquivos. |
| `$yabook diff` | Abre as alterações do agente na sessão em uma aba de diff do VS Code (extensão `apps/vscode`) e grava o `.patch`, sem alterar o projeto. |
| `$yabook diff explain [arquivo]` | Explica cada bloco do diff da sessão em comentários no VS Code. |
| `$yabook configure [commands]` | Entrevista e propõe a configuração local do repositório sem alterar arquivos. |
| `$yabook do configure` | Cria ou atualiza `.yabook/AGENTS.md` a partir da proposta confirmada. |
| `$yabook guardrails` | Audita o comportamento global do YABook sem alterar o perfil Codex. |
| `$yabook do guardrails install\|remove` | Instala ou remove somente o bloco global marcado do YABook. |
| `$yabook rebase [base]` | Inspeciona branch, base, worktree, upstream, divergência e risco de histórico compartilhado; não altera Git. |
| `$yabook do rebase` | Executa somente o rebase seguro previamente inspecionado; não autoriza push, PR, merge ou release. |
| `$yabook status` | Resume branch atual, issue inferida, alterações pendentes e próximo passo recomendado. |
| `$yabook check` | Verifica conformidade com YABook para branch, issue, PR, documentação ou fluxo informado. |
| `$yabook do` | Executa somente a ação pedida: init, plan, sync, apk, issue, branch, PR, release ou merge. |
| `$yabook do apk` | Usa o APK já gerado, prepara a cópia rastreável e limpa cópias antigas da mesma origem. |
| `$yabook continue` | Rejeita uma ação contextual opcional e retoma a solicitação. |
| `$yabook dev` | Prepara, implementa e valida a issue atual. |
| `$yabook dev step` | Implementa somente a etapa atual de um checklist ativo. |
| `$yabook issue package [propósito]` | Prepara um pacote documental estável, sem lista de demandas. |
| `$yabook do issue package` | Cria o pacote aprovado. |
| `$yabook issue` | Gera título e descrição completa de issue no padrão YABook. |
| `$yabook issue title` | Gera apenas o título objetivo da issue. |
| `$yabook issue desc` | Gera apenas o corpo objetivo da issue. |
| `$yabook issue brief` | Condensa a demanda em um contrato curto reutilizável antes de abrir ou desenvolver a issue. |
| `$yabook issue classify` | Analisa labels, `Size`, justificativa curta, confiança e quebra em issues menores, separados do artefato final. |
| `$yabook branch name` | Sugere branch no formato `numero-descricao-curta`, baseada na issue. |
| `$yabook commit message` | Sugere mensagem no padrão `tipo: descrição curta`, considerando o diff atual. |
| `$yabook plan brief` | Resume decisões, dependências, pendências e próxima etapa do planejamento atual. |
| `$yabook pr` | Gera título e descrição completa do PR com base na conversa e no Git. |
| `$yabook pr title` | Gera apenas o título objetivo do PR. |
| `$yabook pr desc` | Gera apenas a descrição do PR. |
| `$yabook pr brief` | Resume a entrega pronta para revisão com validação mínima e riscos. |
| `$yabook release` | Gera descrição de release e orienta tag quando aplicável. |
| `$yabook docs` | Indica onde documentar uma informação no projeto. |
| `$yabook review` | Revisa issue, PR ou documentação contra o padrão YABook. |

`$yabook plan discuss <tema>` permanece como alias de compatibilidade para
`$yabook discuss <tema>`.

## `$yabook resume`

`resume` é um comando de conversa somente leitura, classificado como `C0`. Ele
gera um texto neutro para encaminhar o contexto temático atual a qualquer outro
chat, sem pressupor um destino administrativo ou de desenvolvimento.

Na forma padrão, a skill seleciona o último bloco temático, iniciado após a
última mudança inequívoca de assunto. A seleção é semântica, não baseada em uma
quantidade fixa de mensagens. Na forma explícita, o marco é inclusivo:

```text
$yabook resume
$yabook resume até "quando definimos o formato de saída"
```

A saída registra objetivo ou ajuste, contexto necessário, decisões confirmadas,
restrições ou evidências, pendências e um pedido sugerido ao próximo chat. Ela
usa somente fatos presentes no recorte. Quando o assunto ou o marco for
ambíguo, a skill informa a ambiguidade e pede um limite mais específico, sem
misturar contextos.

O comando não resolve workspace nem consulta arquivos, Git, GitHub, outros
chats ou histórico completo da conversa por prevenção.

## Comandos encadeados

A skill aceita vários comandos em uma única mensagem usando `&`.

Exemplo:

```text
$yabook init & load & commit msg
```

O agente deve interpretar como:

1. `$yabook init`;
2. `$yabook load`;
3. `$yabook commit message`.

Regras:

- executar da esquerda para a direita;
- aceitar o prefixo `$yabook` apenas no primeiro comando;
- aceitar prefixo repetido em comandos seguintes sem erro;
- aplicar aliases antes de executar;
- reaproveitar contexto já coletado;
- reutilizar apenas o contexto mínimo válido do `load`;
- agrupar a resposta por comando;
- evitar repetir o mesmo diagnóstico várias vezes.

O `&` aqui não representa execução paralela. Ele define ordem de execução dentro da skill.

## Help contextual

O help possui três níveis:

- `$yabook help`: índice curto agrupado por finalidade;
- `$yabook help plan`: explica cada comando da família com exemplos;
- `$yabook help planejar a V1 do projeto`: recomenda uma sequência e explica o
  motivo de cada etapa.

Help não executa load automático, não consulta o projeto e não dispara comandos
mencionados no texto. A referência normativa é `references/help.md`.

## Briefs reutilizáveis

Os comandos de brief existem para condensar contexto longo em contratos curtos
e reaproveitáveis dentro da conversa atual.

```text
$yabook issue brief
$yabook plan brief
$yabook pr brief
```

Papel de cada um:

- `issue brief`: resumir a demanda antes da issue, da implementação ou da revisão de escopo;
- `plan brief`: resumir o estado atual do planejamento sem reler a conversa inteira;
- `pr brief`: resumir a mudança pronta para revisão, incluindo validação mínima e riscos.

O brief não é etapa obrigatória antes da issue. A regra é preferi-lo quando ele
realmente economiza releitura:

- demanda curta e já delimitada: vá direto para `issue`;
- demanda longa, espalhada ou com histórico grande: `issue brief` antes ajuda;
- retomada de planejamento ou revisão: `plan brief` e `pr brief` ganham valor quando condensam fontes longas em um contrato curto.

Esses comandos são artefatos textuais `C2`, de baixo custo, e não executam
escrita sem `do`. O limite esperado é de até 1.200 caracteres por brief.

Estrutura comum, quando os campos fizerem sentido:

```md
## Brief

Objetivo:
Escopo:
Fora do escopo:
Critérios de aceite:
Validação mínima:
Riscos:
```

A skill deve preencher apenas fatos sustentados pela conversa e pelas fontes já
válidas. Campo sem utilidade pode ser omitido. Não se deve inventar conteúdo
para completar o modelo.

Depois de gerar um brief válido, rotas posteriores devem preferi-lo antes de
reler issue, planejamento ou histórico extenso. A ampliação de leitura só
acontece quando houver lacuna concreta, conflito, risco ou mudança relevante no
objetivo, no escopo ou no diff.

## `$yabook dev`

`dev` é a autorização orientada ao objetivo de implementar a issue atual.

Ele identifica a demanda, prepara e vincula a branch, atualiza o status,
implementa e valida. Não cria issue silenciosamente e para diante de ambiguidade
ou decisão pendente.

Ao concluir, apresenta `Como testar` com instruções específicas para a mudança,
separando as validações já executadas das verificações manuais pendentes. Quando
não houver teste aplicável, informa o motivo.

```text
$yabook dev
$yabook dev step
$yabook dev & do pr
$yabook dev & do merge
```

Sozinho, `dev` para antes do commit. Com `do pr`, entrega o PR completo. Com
`do merge`, também integra depois das validações.

Toda execução de `$yabook dev` deve encerrar com uma revisão técnica usando os
títulos exatos `O que foi feito`, `Como foi feito`, `Por que foi feito assim` e
`Observações para revisão`. Resumo livre, lista de alterações, seção `Agora`,
seção `Validações` ou texto equivalente não substituem esse bloco.

`$yabook dev step` é a variante incremental. Ela exige uma etapa atual
inequívoca, executa somente essa etapa, não avança para os próximos itens sem
confirmação e mantém a revisão técnica restrita à etapa atual.

### Criação e vínculo de branch

`$yabook do branch` e a preparação executada por `$yabook dev` devem partir de
uma issue inequívoca. A skill cria a branch com
`gh issue develop <numero> --name <nome> --base <base> --checkout`, que cria a
branch no GitHub já associada à issue e prepara o tracking local num comando.

Se o `gh` falhar, a skill pode usar Git para criar e publicar a branch dentro da
autorização recebida, mas deve informar que o vínculo ficou pendente e orientar
a associação manual pela seção Development da issue.

## `$yabook do`

`$yabook do` é o comando operacional mais flexível da skill.

O `:` é opcional:

```text
$yabook do commit pr
$yabook do: commit pr
```

Ele aceita artefatos explícitos:

```text
$yabook do issue
$yabook do branch
$yabook do init
$yabook do plan
$yabook do plan roadmap
$yabook do sync
$yabook do pr
$yabook do release
$yabook do issues
$yabook do issue branch pr
$yabook do pr merge
```

Também aceita linguagem natural:

```text
$yabook do uma issue, uma branch e um PR para main
$yabook do abra um PR e faça merge
$yabook do só uma issue para essa tarefa
```

Regras:

- criar somente o que foi pedido;
- cumprir automaticamente os pré-requisitos do objetivo autorizado;
- permitir que `do pr` crie commits coerentes, envie a branch e abra ou atualize o PR;
- permitir que `do merge` prepare o PR ausente e integre após validar condições;
- usar `do init` para aplicar a inicialização proposta;
- usar `do plan` para consolidar decisões, sem commit automático;
- usar `do plan roadmap` para criar estrutura e somente o próximo bloco;
- usar `do sync` para atualizar somente a skill instalada e validar o resultado;
- não fazer merge se a pessoa não pediu merge explicitamente;
- conferir contexto local antes de criar artefatos;
- sugerir ou aplicar labels e `Size` em issues;
- vincular ao Project quando a ferramenta permitir;
- informar valor manual quando Project ou `Size` não puderem ser aplicados pela ferramenta.

Para squash merge:

- rodar `skills/yabook/scripts/yabook_squash.py gh pr merge <n> --squash`;
- o script usa `Título do PR (#numero)` no assunto e o histórico de commits da
  branch contra a base no corpo.

## Classificação de issue

O comando `$yabook issue classify` deve retornar:

- labels oficiais úteis à organização da demanda;
- `Size` de `1` a `5`;
- justificativa curta;
- nível de confiança;
- sugestão de quebra quando `Size` for `5`.

Justificativa, confiança e sugestão de quebra são análise auxiliar. `$yabook
issue` entrega somente o artefato operacional e usa as labels canônicas do
YABook, sem inventar nomes ou exigir uma combinação fixa de categorias.

`Size` é campo do GitHub Project. Não é label e não deve entrar no título da issue.

## Carregamento progressivo e `$yabook load`

O primeiro comando não carrega uma sessão completa. A skill reconhece a rota e
busca diretamente apenas as instruções e evidências necessárias.

Comandos instantâneos, como `help`, `mode`, `steps` e `resume`, não resolvem
repositório.
Comandos locais consultam somente workspace e estado mínimo. Artefatos,
planejamento e execução carregam suas referências específicas.

`$yabook load` é explícito e usa `references/session-minimo.md`. Ele:

1. resolve o workspace;
2. valida `.git`, remote e regras locais;
3. registra branch e resumo do worktree;
4. não carrega formatos, GitHub ou planejamento antecipadamente.

O `cwd` é o último candidato, não a fonte principal. Se ele apontar para outro
repositório, o agente não deve executar nele antes de conferir o workspace.
Qualquer divergência entre IDE, arquivos ativos, repositório mencionado,
contexto, `cwd` e remote bloqueia operações de escrita até a pessoa confirmar a
raiz correta.

Depois de carregar, o agente reutiliza somente raiz, remote, branch, regras
locais e resumo do worktree. Cada comando posterior ainda consulta sua referência
específica. A família `plan` usa uma subreferência por operação.

Sincronização exige `references/sync.md`. A verificação é somente leitura;
qualquer atualização da instalação exige `do sync`.

## Acompanhamento de etapas

`$yabook steps` mantém uma sequência recomendada visível durante a conversa.
Enquanto houver itens abertos, o agente repete um checklist compacto no final
de cada resposta, usando `✅` para concluído, `➡️` para a próxima etapa e `⬜`
para as demais.

`$yabook steps` fala da lista inteira. `$yabook step` fala somente da etapa
atual, detalhando objetivo, abordagem, dúvidas e possíveis ajustes sem executar
alterações.

O checklist pode ser atualizado por subcomando ou por confirmação inequívoca em
linguagem natural. Seu estado é temporário e não deve ser salvo em arquivo,
memória permanente, issue ou Project.

Ao criar uma lista com `$yabook steps start`, o agente deve propor etapas
objetivas de desenvolvimento do ajuste. Não use etapa inicial genérica de
preparação, leitura de contexto ou setup, nem etapa final genérica de validação,
teste geral, commit ou PR. Validações específicas pertencem à execução da etapa.

Enquanto estiver ativo, cada ação relevante é comparada com o fluxo atual. A
skill distingue etapa antecipada, desvio válido, ação prematura, trabalho
desnecessário, incompatibilidade e mudança estrutural.

Ajustes objetivos podem recalcular somente etapas pendentes. Etapas concluídas
permanecem no histórico. Mudanças de objetivo, escopo ou decisões exigem
confirmação antes de remodelar o checklist.

Esse recurso não substitui `$yabook plan` nem executa comandos; fora de `auto`,
mantém as autorizações de escrita documentadas.

`auto` dispensa aprovação de checkpoints; `dev step` continua limitado à etapa
solicitada. A ativação do modo não conclui etapas do checklist.

## Modos de colaboração

`$yabook mode` reduz a necessidade de prompts longos para ajustar como a IA deve
atuar durante a conversa.

`study`, `work` e `prod` mantêm as autorizações existentes. `auto` dispensa
`do`, `bypass` e aprovação de checkpoints dentro do objetivo delegado, mantendo
organização, validação, preservação do trabalho e permissões do ambiente.

| Modo | Uso |
| --- | --- |
| `study` | Estudo interativo e detalhado de um tema. |
| `work` | Mentoria para a pessoa usuária implementar uma tarefa real. |
| `prod` | Execução delegada ao agente, dentro das autorizações existentes. |
| `auto` | Execução contínua do objetivo delegado, sem confirmações intermediárias do método. |

Exemplos:

```text
$yabook mode: work
$yabook mode: prod - faça os ajustes no estilo do site
$yabook def mode work for front-end
```

Em `mode: work`, a IA deve guiar o próximo passo, fazer perguntas e revisar o
código enviado. Ela não deve entregar a implementação completa por padrão.

Em `mode: study`, a IA deve ensinar com teoria, prática, exemplos pequenos,
perguntas de checagem e adaptação às dúvidas.

Em `mode: prod`, a IA pode implementar, validar e relatar a entrega, desde que
a solicitação também tenha autorização suficiente para a escrita necessária.

`mode: work` é modo de colaboração. `$yabook dev` continua sendo o comando
operacional que prepara, implementa e valida a issue atual.

Mesmo com contexto mínimo disponível, o agente consulta fontes atuais quando:

- precisar de `git diff` para commit, PR ou release baseados no código atual;
- a tarefa for `init`, `docs`, `check`, `review` ou `do` com ação real no GitHub;
- o pedido contrariar o padrão carregado;
- houver dúvida sobre regra local não capturada no load;
- o contexto estiver incompleto;
- a pessoa pedir validação de conformidade.

O carregamento não é memória permanente. Em uma nova conversa, o comando deve ser executado novamente.


Ative a autonomia explicitamente:

```text
$yabook mode: auto - implemente as melhorias e organize os commits
```

Sem objetivo anexado, o modo é ativado e aguarda uma demanda. Pedidos informativos
e prévias continuam sem escrita. Dentro do objetivo, o agente investiga,
implementa, valida, organiza branches e commits e escolhe issue individual,
pacote ou ajuste pontual documentado. Push, PR e merge de PR entram
no objetivo sem pedido separado.

A ativação vale para a conversa no projeto atual até outro modo. Troca de
projeto ou nova sessão encerra a autorização. Não persista `auto` por área nem
transfira sua ativação por `resume`. Preserve alterações existentes, use isolamento
quando necessário e interrompa somente por decisão indispensável, risco concreto
de perda ou aprovação exigida pelo ambiente.

## Saídas esperadas

A skill deve entregar texto pronto para uso.

Regras de saída:

- responder em português do Brasil;
- ser objetiva;
- evitar explicação longa quando a pessoa pediu só um artefato;
- agrupar respostas por comando quando a pessoa usar `&`;
- colocar contexto extenso para IA em `<details>` apenas quando útil;
- não incluir validações genéricas em issue;
- seguir o formato documentado do YABook em vez de copiar formatos históricos de issues ou PRs do projeto, salvo pedido explícito;
- apontar exceções e riscos antes de executar ações irreversíveis.
- sugerir mensagem de commit ao final quando alterar arquivos em repositório que segue YABook.

## Limites

A skill não substitui leitura do repositório.

Ela não deve:

- inventar padrão quando o YABook já define;
- sobrescrever arquivos existentes sem aviso;
- criar pastas vazias para preencher template;
- executar merge sem pedido explícito;
- executar escrita sem autorização documentada (`do`, `dev`, `bypass` ou `auto`);
- tratar `Size` como label;
- criar memória permanente a partir de `$yabook load`;
- carregar referências alheias ao comando apenas por precaução;
- persistir checklist de `$yabook steps` fora da conversa atual;
- documentar no YABook conteúdo específico de produto.

## Manutenção

Ao alterar a skill:

1. Atualize `SKILL.md` quando mudar gatilho, workflow ou padrão central.
2. Atualize `references/roteamento.md` quando mudar comando, alias ou encadeamento.
3. Atualize a referência específica quando mudar regra de GitHub, documentação, IA, help, init, planejamento, sessão ou sincronização.
4. Atualize este documento quando a mecânica da skill mudar.
5. Rode a validação da skill e `git diff --check`.

Comando de validação:

```bash
quick_validate.py skills/yabook
```

### Verificações automáticas

O workflow `Testes` (`.github/workflows/testes.yml`) roda em cada PR só as
conferências rápidas, num job só: título e branch do PR, versão do pacote, prova real, avaliação do ranking da memória, orçamento de
contexto e validação do plugin. A `main` e a `dev` exigem os checks `ubuntu-latest · Python 3.x` e
`Validação do plugin`; o job publica o segundo com o resultado da validação. Em PR só de documentação
fora de `skills/`, as conferências terminam em segundos. Com os checks verdes, `gh pr merge --auto --merge` integra o
PR na `dev` sem acompanhamento.

O PR é barrado se o título começar por tipo (`feat:`, `fix:`) ou se a branch não for `numero-descricao-curta`, com o
número de uma issue deste repositório; número de card do Tasks ou de PR não serve. Os PRs entre `dev` e `main` não
precisam de issue. Ajuste liberado com `bypass` também não: ponha no corpo do PR a linha
`Ajuste pontual via YABook bypass, sem issue.` Título e corpo se corrigem no próprio PR; branch errada pede outra
branch e outro PR. O botão Revert do GitHub cria branch fora do formato: reverta por uma branch com o número da issue
ou com `bypass`.

A suíte da skill e os testes da extensão (`.github/workflows/suite.yml`) rodam na release, no commit
integrado na `main`, com Python 3.10 e o atual. O plugin só é publicado se eles passarem; veja a
[release](../processos/release-do-plugin.md). Na `dev`, a mesma suíte roda todo dia com Python 3.10, só quando
houve commit desde a última suíte verde, e sob demanda em qualquer branch.

Cada versão do Python roda em seis partes ao mesmo tempo, e o job `Suíte · Python <versão>` só passa se todas
passarem. `.github/scripts/parte_da_suite.py` divide os arquivos de teste pelo tempo gravado em `tempos_da_suite.json`;
arquivo novo entra sozinho, com o tempo médio. Para voltar à suíte num job só, reverta por PR a mudança que a dividiu
(#1268). Os nomes exigidos são os mesmos, então a regra da `dev` não muda.

Nos PRs para a `dev`, a suíte roda antes do merge (`.github/workflows/suite-do-pr.yml`), e a `dev`
exige os checks `Suíte do PR / Suíte · Python 3.10` e `Suíte do PR / Suíte · Python 3.x`. A regra vale
enquanto o repositório for público, porque os minutos do Actions são grátis. PR sem os dois checks, aberto antes
da regra ou com a base trocada para a `dev`, fica barrado até um push, `gh pr update-branch` ou fechar e reabrir.

Para deixar de exigir a suíte no PR, nesta ordem, e antes de tornar o repositório privado:

1. Em Settings > Branches, na regra da `dev`, retire os dois checks da lista de exigidos.
2. Por PR, remova `suite-do-pr.yml`, o teste `test_pull_request_to_dev_runs_the_whole_suite_under_the_required_names`,
   estes parágrafos e a menção em `AGENTS.md`. Se o teste ficar, a suíte quebra e a release não publica.

Na ordem inversa, os PRs esperariam checks que não existem mais.

Para levar a entrega do PR ao fim em poucos comandos, em qualquer repositório do GitHub:

```bash
python3 <skill>/scripts/yabook_entregar.py                    # confere e diz o que falta
python3 <skill>/scripts/yabook_entregar.py --publicar --titulo "Título" --corpo pr.md
python3 <skill>/scripts/yabook_entregar.py --integrar 12 --metodo merge --limpar --sincronizar
```

Sem `--base`, o PR vai para a branch de integração de onde a entrega saiu, como `dev` ou `main`; se couber mais de
uma, o comando pergunta. Branch `release/x.y.z` vai para a `main`. Título com tipo, como `feat:`, só passa onde a maioria dos últimos PRs já usa.
Em `--metodo`, use o que o repositório define para a branch de destino: `merge` ou `squash`.
Cada opção autoriza uma etapa: enviar e abrir o PR, integrar aquele PR, apagar a pasta e
as branches, atualizar o plugin (só no YABook). Sem a opção, o comando espera os checks,
para antes da etapa e mostra o comando que falta. Rodar de novo continua de onde parou.
Rode a limpeza de fora da pasta que vai sair. Termina com 0 sem nada pendente, com 1 em
falha, com 3 se faltar uma decisão e com 4 se os checks ainda rodam. Para desligar, grave
`"entregar": {"ligado": false}` no config do YABook.

Um repositório pode exigir revisão independente para juntar, com `.yabook/entregar.json` versionado:

```json
{"ligado": true}
```

- **Abertura:** `--publicar` termina ao abrir o PR, com 0, sem esperar os checks. A saída traz o pedido pronto para um
  ajudante `yabook:revisor-as-cegas`, com o PR e o commit. Peça a revisão na hora.
- **Correção:** `--publicar` num PR aberto envia os commits e termina. Se a última revisão barrou, traz outro pedido;
  nos demais envios, só avisa que a revisão anterior não vale para o commit novo.
- **Integração:** `--integrar N` exige os checks e a revisão que liberou o commit que entra. O veredito é a última
  linha da resposta do revisor, a mesma do registro de uso: `VEREDITO: passou | PR 12 | commit <sha> | barram 0`, ou
  `barrou` e quantos apontamentos barram. Vale o mais novo do commit; linha torta ou contraditória não libera e
  derruba um `passou` anterior. Sem ele, o comando para, diz o motivo e mostra o pedido.

O veredito sai das gravações do Claude Code neste PC, em `~/.claude/projects`: revisão feita em outro PC ou no Codex
não é vista. Nesse caso, se ela liberou o commit que entra, junte pelo `gh`, com o ok da pessoa, e registre no corpo
do PR quem revisou, o commit e o motivo. O `passou` só vale se um pedido daquela gravação citou o PR e o commit, e
deixa de valer se há commit ou push nos comandos do revisor, em qualquer pasta, ou se a gravação está corrompida.
Escrita por outro caminho, como `gh api`, não é vista. O `barrou` vale sempre, mesmo que a retomada do revisor não
cite o PR.

A configuração lida é a da base do PR no GitHub e, enquanto ela não tiver o arquivo, a do commit entregue. Para voltar
atrás, grave `{"ligado": false}` na base, por PR: o comando volta a esperar os checks e a juntar sem veredito. Apagar
o arquivo não basta, porque o PR já aberto que ainda o traz continua com a revisão ligada. Sem o arquivo na base e no
PR, nada disso existe. Com o GitHub fora do ar, o comando só para se o arquivo estiver no commit, na pasta de trabalho
ou na cópia local da base; sem nenhum deles, segue como antes.

Para o comando já mostrar o método de cada base, acrescente `"metodo": {"dev": "merge"}`.

No PC, antes do PR, rode só os testes da parte alterada, a partir da raiz:

```bash
python .github/scripts/testar.py            # escolhe, roda, espera e resume
python .github/scripts/testar.py --listar   # só mostra a escolha
```

O comando escolhe pelos arquivos alterados na branch em relação à `dev`, com ou sem commit: os testes
que importam ou citam cada um, o orçamento de contexto para Markdown da skill e os
testes da extensão para `apps/vscode/`. Num módulo usado por muitos testes, roda os
que levam o nome dele e informa quantos ficaram para a suíte (com `--listar`).

Rodam primeiro os testes alterados e os que, no histórico do Git, mais mudam junto com os arquivos da branch; os que
medem tempo ficam por último, um por vez. Cada falha é avisada na hora, com o registro dela.

A saída traz só o total, o que falhou e o trecho do erro; o registro completo fica na
pasta temporária informada. O que falha é repetido uma vez, sozinho: se passar, aparece
como **instável**, com o nome e o erro. Termina com 1 se algum teste falhar, com 4 se só
houver instável e com 3 se um arquivo não tiver teste conhecido; nesse caso, escolha o
teste à mão ou diga no PR que não há. Para desligar, grave `"testes": {"ligado": false}`
no config do YABook.

As telas do Tasks têm testes próprios, que usam o Chrome, o Edge ou o Chromium
instalado com dados de exemplo. Ficam fora da suíte e levam de 1 a 2 minutos. O comando
acima os roda quando eles mudam; se só a tela mudou, ele lembra de rodar à mão:

```bash
python -m unittest discover -s skills/yabook/tests/telas
```

Se um teste falhar, a saída informa onde ficou a imagem da tela. Sem navegador, os
testes são pulados.

A suíte cria repositórios Git temporários e precisa de `user.name` e
`user.email` configurados. Os scripts usam só a biblioteca padrão; no Windows
sem o pacote `tzdata`, o fuso de São Paulo cai para -03:00 fixo.

## Medir o contexto injetado pelos hooks

Cada injeção dos hooks registra, só nesta máquina, o hash da sessão, os tokens
estimados (4 caracteres por token) e o componente: regras, git, tarefa e memória.
Nada do texto é gravado e a medição não altera o que é injetado.

```powershell
python skills/yabook/scripts/yabook_context_report.py --dias 7 --sessoes 5
```

O relatório traz o total por componente e as sessões mais pesadas. É a base do
ciclo de uso de tokens; a estimativa por caracteres é aproximada.

## Aviso de contexto grande

Desligado por padrão. Ligado, um programa mede, sem modelo, o contexto da última resposta gravada pelo Claude Code e
avisa uma vez por limite. Não limpa nem troca a conversa.

```json
"avisar_contexto": {"ligado": true, "chat": [250000, 300000], "ajudante": 200000}
```

Os limites são opcionais e, sem eles, valem os do exemplo. O que cada um pede:

- **Chat, 250 mil:** trocar de conversa na próxima etapa concluída.
- **Chat, 300 mil:** trocar na primeira pausa segura.
- **Ajudante, 200 mil:** não mandar outro pedido a ele e abrir um novo com uma passagem curta.

| Quem passou do limite | Quem recebe | Quando |
|---|---|---|
| Chat | O próprio chat | No próximo pedido ou ferramenta da lista abaixo |
| Ajudante | Quem o abriu | No próximo pedido ou ferramenta da lista, depois que o ajudante para |
| Ajudante aberto por outro ajudante | O ajudante que o abriu; se ele não buscar o aviso em 10 minutos, o chat | Igual ao anterior |

No meio do turno, o aviso sai depois de `Bash`, `PowerShell`, `Monitor`, `Read`, `Edit`, `Write`, `MultiEdit` e
`NotebookEdit`, quando terminam sem erro. Nas outras, como `Agent`, `Grep`, `WebFetch` e MCP, ele espera uma ferramenta da
lista ou o próximo pedido.

O limite volta a valer na primeira resposta depois de compactar ou quando o contexto cai abaixo de 80% dele. A compactação
é procurada nos últimos 4 MB da gravação; se a resposta ficar mais longe que isso, ela não é vista nem registrada. Vale só
para o Claude Code.

Nos [plugins separados](../../plugins/separados/README.md), ainda um protótipo, este aviso não existe: o pacote base tem um
hook próprio, que não mede o contexto, e não recebe `SubagentStop` nem `SessionEnd`.

Cada aviso, compactação e limpeza vira uma linha em `contexto-trocas.jsonl`, ao lado do config, só nesta máquina: hora
de São Paulo, conversa, chat ou ajudante, tamanho antes e depois e o card, quando o YABook já o conhece. Nada do texto é
gravado, e o arquivo gira aos 2 MB. No `/clear`, a conversa encerrada registra o `antes` e a nova, o `depois`, em linhas
separadas: o Claude Code não informa a ligação entre as duas. O Claude Code dá 1,5 segundo aos hooks do `/clear`; se a
máquina demorar mais, o `antes` não é gravado.
