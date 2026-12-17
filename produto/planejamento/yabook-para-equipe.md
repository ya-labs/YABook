# YABook para uso pela equipe

Planejado em 17/12/2026 ([épico #834](https://github.com/ya-labs/YABook/issues/834),
[issue #835](https://github.com/ya-labs/YABook/issues/835)). **Estado: direção aprovada,
desenvolvimento não iniciado.** Falta definir onde fica a memória da equipe (seção
[Decisões](#decisões)). O andamento fica no GitHub.

## Resumo

O YABook cresceu para atender uma pessoa que dividia o trabalho entre Claude e Codex. Para
servir à equipe, a direção é:

1. **Separar em três plugins:** memória, método e Tasks. Cada um com seu contexto, seus hooks
   e sua versão.
2. **Retirar as travas do hook.** A proteção que importa já existe no GitHub, e nenhum
   bloqueio do período medido evitou perda de trabalho.
3. **Começar pela memória.** Ela quase não depende do resto do código, é o que o primeiro
   colega quer usar e é o que precisa provar valor contra as alternativas.

Até a memória separada passar no piloto, o Tasks, os agentes e o painel não recebem função nova.

## Situação medida

Fonte: `hook-stats.jsonl` de uma máquina, de 14/12 14:18 a 17/12 14:14 (557 mensagens da
pessoa, Claude e Codex), código da `main` em 17/12 e transcrições locais do Claude.

### Tamanho de cada parte

| Parte | Linhas de código |
|---|---:|
| Tasks (runtime, CLI e quadro) | 17,3 mil |
| Memória (runtime e CLI) | 4,3 mil |
| Extensão do VS Code | 2,7 mil |
| Hook, em um único arquivo para os cinco eventos | 2,1 mil |

A skill tem 99 arquivos de referência, com 39 mil palavras. A memória importa código do Tasks
em um só ponto, o mapa visual (`memory_runtime/map.py`). O acoplamento de verdade está no
`yabook_hook.py` e no `SKILL.md`, que carregam tudo para todos.

### Hooks

| Medida | Valor |
|---|---|
| Processos iniciados pelos hooks | 10.980, cerca de 20 por mensagem |
| Tempo de hook por mensagem | 4,3 s em média, somando prompt e ferramentas |
| Início de sessão | mediana de 2,2 s no Claude |
| Contexto no início da sessão | 1.625 tokens, sempre no teto: Tasks 38%, memória 34%, regras 28% |
| Bloqueios registrados | 165 |
| Bloqueios gerados pela suíte de testes | 120 |
| Bloqueios reais | 45 |

Os 45 bloqueios reais:

| Motivo | Quantidade |
|---|---:|
| Edição em branch protegida | 11 |
| Issue fora do Project, sem Size ou sem número reconhecido | 9 |
| Merge sem pedido (regra já retirada na #727) | 7 |
| Push em branch protegida | 6 |
| Pasta do comando não identificada | 4 |
| Comando que citava o arquivo do hook ou das travas | 4 |
| Destino ou autorização da memória | 3 |
| Comando de prévia | 1 |

- Nenhum foi por force push, `reset --hard`, `clean` ou `stash drop`, que são as ações em que
  se perde trabalho.
- A pessoa liberou 6 logo depois.
- 39 das 435 issues do repositório têm hook, trava ou bloqueio no título. Na revisão de 14/12,
  41 de 90 PRs tocaram o `yabook_hook.py`.
- A `main` deste repositório já recusa force push e exige os checks, sem depender do hook.

Até a [#839](https://github.com/ya-labs/YABook/issues/839), dois arquivos de teste
(`test_issue_project_gate.py` e `test_agent_portability.py`) gravavam bloqueios falsos na
telemetria real, 8 por execução da suíte. Nas leituras do `hook-stats.jsonl` gravado antes dela,
cada execução é uma rajada de negações a menos de 10 s uma da outra: 1 de edição em branch
protegida e, segundos depois, todas no mesmo segundo, 6 de issue fora do Project e 1 de Size
ausente. A rajada inteira sai da contagem, com as linhas `PreToolUse` de 92 caracteres gravadas
nesse segundo. Negação fora desse formato conta como real, mesmo com o mesmo motivo. O critério
vale na análise, sem filtro no código: o arquivo e o formato não mudam, e as linhas falsas saem
do log bruto com a rotação. Os resumos diários de `metricas/` desses dias já as somaram em
`bloqueios`; nas comparações, desconte 8 por rajada. O maior bloqueio apontado na
[revisão de 14/12](../revisoes/2026-12-14-retro.md), 102 casos de issue fora do Project, é
compatível com 17 execuções da suíte. É uma hipótese, mas a proposta baseada nesse número
([#751](https://github.com/ya-labs/YABook/issues/751)) precisa ser reavaliada.

### Memória

| Medida | Valor |
|---|---|
| Registros na base | 721 |
| Registros injetados pelo hook | 819, em 238 respostas |
| Registros injetados com sinal de uso | 20 (2,4%) |
| Contexto gasto na injeção por mensagem | 233 mil tokens, 34% de tudo que o hook injeta |
| Consultas feitas por iniciativa do agente | 54, mediana de 686 tokens |
| Gravações de aprendizado | 82 |

- O sinal de uso é uma heurística: citação, consulta pelo código ou termo técnico na ação.
  Pode deixar de contar uso indireto.
- Um mesmo registro sobre outra ferramenta foi injetado em 91 mensagens.
- Aviso automático de subagente também dispara a busca, como se fosse pedido da pessoa.
- O compartilhamento atual liga a base de uma pessoa como fonte de outra. O filtro de escopo
  roda na máquina de quem lê, então **dar acesso ao Sales Mobile é dar leitura da base inteira**,
  com preferências pessoais e outros projetos.

### Distribuição

O workflow de release do plugin falha em todos os merges recentes, porque o GitHub Actions não
tem permissão para abrir PR. A última versão registrada é a 0.20.0, e o plugin está na 0.36.
Hoje um colega só instala a partir do código.

## Direção

### As partes

| Plugin | Para quem | Contém | Hooks |
|---|---|---|---|
| `yabook-memoria` | Equipe, desde o início | Consultar, aprender, revisar e sincronizar a base | Um aviso curto no início da sessão, a pista na hora do erro e o envio em segundo plano |
| `yabook` (método) | Quem quer o fluxo de issue, branch e PR | Skill de desenvolvimento, planejamento, revisão e documentação | Nenhum |
| `yabook-tasks` | Quem toca várias frentes | Quadro, horas, agentes, lembretes e captura das rodadas | Registro em segundo plano, sem texto para o agente durante as ferramentas |

A extensão do VS Code mostra só as partes instaladas. Medição, atritos e retro viram
ferramenta de manutenção do repositório e deixam de rodar para quem só usa.

O repositório continua um só. Cada plugin é montado na publicação com uma cópia do código
comum, porque o Claude Code não carrega arquivo de fora da pasta do plugin
([plugins](https://code.claude.com/docs/en/plugins-reference)). Um plugin pode declarar
dependência de outro, que é instalado junto
([dependências](https://code.claude.com/docs/en/plugins/dependencies.md)).

### O que acontece com cada função do hook

| Função hoje | Destino | Motivo |
|---|---|---|
| Travas de Git e de edição em branch protegida | Retirar | O GitHub protege a `main`; regra de permissão do Claude Code cobre o resto, para quem quiser |
| Exigir Project e Size antes da branch | Retirar | A criação da issue num comando só resolve na origem |
| Exigir tarefa antes de editar | Retirar | É controle do Tasks imposto a todo trabalho |
| Interpretar o pedido da pessoa por expressões fixas | Retirar | Só existia para alimentar as travas |
| Conferir caminho e código da proposta da memória | Passar para a própria CLI | Quem grava deve validar |
| Enviar o estado do Git a cada comando | Retirar | O agente consulta quando precisa |
| Buscar memória a cada mensagem | Desligar por padrão | 2,4% de uso |
| Buscar memória quando uma ferramenta falha | Função nova, no `yabook-memoria` ([#848](https://github.com/ya-labs/YABook/issues/848)) | Entrega o que a base já sabe antes de o agente repetir o erro |
| Índice da memória no início da sessão | Manter, reduzido | Mostra o que existe e como buscar |
| Publicar a memória | Já saiu do hook ([#817](https://github.com/ya-labs/YABook/issues/817)) | Envio em processo próprio |
| Rodadas, horas e título do chat | Passar para o `yabook-tasks`, em segundo plano | O agente não precisa esperar nem ler |
| Correções, atritos e cobrança de reflexão | Retirar do uso comum | Sem efeito na revisão de 14/12 |

### Memória da equipe

Proposta ainda em aberto, a definir na [#844](https://github.com/ya-labs/YABook/issues/844).

- **Duas bases:** a pessoal continua privada e a da equipe fica em repositório próprio, com os
  projetos compartilhados. A consulta lê as duas; a gravação escolhe pelo projeto.
- **Entrada na base da equipe com revisão:** o agente propõe e uma pessoa aprova. A base
  pessoal segue automática.
- **Conferência antes de publicar:** nome de cliente, credencial e dado pessoal barram o envio
  para a base da equipe. Aqui a recusa faz sentido, porque publicar não tem volta.
- **Faxina antes de copiar:** só entram na base nova os registros revisados do projeto.

### Provar que vale a pena

A memória só vai para o restante da equipe se ganhar em tarefas reais. O teste usa o mesmo
conjunto de 10 a 20 tarefas já resolvidas do Sales Mobile em quatro condições:

1. sem memória;
2. só com `CLAUDE.md` e a memória nativa do Claude Code;
3. YABook por consulta do agente;
4. YABook com injeção por mensagem.

Compara acerto, tempo, tokens e quantas vezes a pessoa precisou explicar de novo. Se a opção 2
empatar, o YABook fica com o que falta nela: base compartilhada, revisão e histórico.

## Fases

Cada fase só começa com o critério de saída da anterior cumprido.

| Fase | Entrega | Critério de saída |
|---|---|---|
| **0. Parar de atrapalhar** | Testes sem gravar na telemetria real. Travas retiradas. Estado do Git e cobranças fora do contexto. Release do plugin funcionando | Uma semana de uso sem bloqueio do YABook |
| **1. Memória separada** | Plugin `yabook-memoria`, definição da memória da equipe, guia de instalação e piloto com um colega no Sales Mobile | Colega usa por duas semanas sem desligar, e a instalação leva um comando e um guia curto |
| **2. Provar a memória** | Comparação nas quatro condições e ajuste do que ficar ligado por padrão | Resultado escrito, com decisão de seguir, reduzir ou parar |
| **3. Método e Tasks separados** | Plugins `yabook` e `yabook-tasks`, com hooks em segundo plano e contexto inicial reduzido | Cada parte instala e remove sem afetar as outras |
| **4. Equipe** | Segunda e terceira pessoas, canal de dúvidas, versão estável e política de mudança | Critérios de aceite do épico #834 |

A fase 1 cria o hook da memória do zero, em vez de recortar o atual. Assim o colega não herda
travas, e o uso da pessoa não muda até a fase 3.

### Entregas registradas

| Fase | Issue | Entrega | Depende de |
|---|---|---|---|
| 0 | [#839](https://github.com/ya-labs/YABook/issues/839) | Isolar a telemetria real da suíte de testes | |
| 0 | [#840](https://github.com/ya-labs/YABook/issues/840) | Retirar do hook as travas e a leitura do pedido | [#839](https://github.com/ya-labs/YABook/issues/839) |
| 0 | [#841](https://github.com/ya-labs/YABook/issues/841) | Retirar do contexto o estado do Git e as cobranças | [#839](https://github.com/ya-labs/YABook/issues/839) |
| 0 | [#842](https://github.com/ya-labs/YABook/issues/842) | Fazer a publicação do plugin funcionar | |
| 1 | [#843](https://github.com/ya-labs/YABook/issues/843) | Separar a memória em um plugin próprio | [#842](https://github.com/ya-labs/YABook/issues/842) |
| 1 | [#848](https://github.com/ya-labs/YABook/issues/848) | Entregar a pista da memória na hora do erro | [#843](https://github.com/ya-labs/YABook/issues/843) |
| 1 | [#849](https://github.com/ya-labs/YABook/issues/849) | Evitar que a busca esconda o registro certo | |
| 1 | [#850](https://github.com/ya-labs/YABook/issues/850) | Apontar o registro existente ao gravar repetido | |
| 1 | [#844](https://github.com/ya-labs/YABook/issues/844) | Definir como a equipe compartilha a memória | Decisão 3 |
| 1 | [#845](https://github.com/ya-labs/YABook/issues/845) | Testar a memória separada com um colega | [#843](https://github.com/ya-labs/YABook/issues/843) e [#844](https://github.com/ya-labs/YABook/issues/844) |
| 2 | [#846](https://github.com/ya-labs/YABook/issues/846) | Comparar a memória com as alternativas | Fase 1 |
| 3 | [#847](https://github.com/ya-labs/YABook/issues/847) | Separar o método e o Tasks em plugins próprios | [#846](https://github.com/ya-labs/YABook/issues/846) |

A fase 4 será detalhada depois do piloto.

## Indicadores

| Indicador | Hoje | Alvo |
|---|---|---|
| Bloqueios reais por semana | cerca de 100, projetando 45 em 3 dias | 0 |
| Contexto no início, só memória | 1.625 tokens com tudo ligado | até 400 |
| Contexto por mensagem, só memória | mediana de 453 tokens com tudo ligado | 0 por padrão |
| Tempo de hook por mensagem | 4,3 s | até 0,3 s |
| Registros entregues que foram usados | 2,4% | acima de 30% nas consultas do agente |

Os alvos são propostas e serão revistos com a medição da fase 0.

## Decisões

### Definidas pela pessoa

- Separar as funções é a primeira prioridade; mudar como os hooks funcionam é a segunda.
- O primeiro uso fora do autor é só com a memória, no Sales Mobile.
- O Claude é o host principal da equipe.

### Confirmadas em 17/12/2026

| # | Tema | Decisão | Alternativa recusada |
|---|---|---|---|
| 1 | Separação | Três plugins no mesmo repositório. Plugin ausente não gasta contexto nem roda hook | Um plugin com chaves, porque os hooks continuariam rodando para sair sem fazer nada |
| 2 | Travas | Retirar | Manter desligadas por padrão, o que preserva o código e a manutenção dele |
| 4 | Codex e Kilo | Congelar os dois: o que funciona fica, sem função nova. No período, 11% das mensagens vieram do Codex | Manter o Codex em paridade |

### Em aberto

| # | Pergunta | Recomendação | Situação |
|---|---|---|---|
| 3 | Onde fica a memória da equipe? | Repositório próprio, com revisão na entrada. Ligar a base pessoal como fonte está pronto hoje, mas expõe a base inteira | A pessoa quer pensar mais e trabalhar antes na própria memória ([#844](https://github.com/ya-labs/YABook/issues/844)) |

O desenvolvimento ainda não foi autorizado: por enquanto o trabalho é só de registro.

### Efeito nas issues abertas

- **Encerram com a retirada das travas ([#840](https://github.com/ya-labs/YABook/issues/840)):** [#710](https://github.com/ya-labs/YABook/issues/710) e [#762](https://github.com/ya-labs/YABook/issues/762).
- **Encerram ou são revistas com a [#841](https://github.com/ya-labs/YABook/issues/841):** [#757](https://github.com/ya-labs/YABook/issues/757), já incluída no escopo, e [#756](https://github.com/ya-labs/YABook/issues/756), que pede
  uma cobrança nova.
- **Vieram para este épico:** [#750](https://github.com/ya-labs/YABook/issues/750) (injetar menos memória) e [#759](https://github.com/ya-labs/YABook/issues/759) (avaliar mudança na
  busca).
- **A reavaliar:** [#751](https://github.com/ya-labs/YABook/issues/751), justificada por números contaminados pela suíte.
- **Suspensas até a fase 3:** as funções novas dos épicos [#692](https://github.com/ya-labs/YABook/issues/692) e [#746](https://github.com/ya-labs/YABook/issues/746), e as issues
  [#815](https://github.com/ya-labs/YABook/issues/815) e [#818](https://github.com/ya-labs/YABook/issues/818).
- **Suspensa pelo congelamento do Kilo:** [#816](https://github.com/ya-labs/YABook/issues/816).

## Riscos e o que falta verificar

- **A causa do problema do colega é hipótese.** Ele citou atrapalhar o fluxo, e os hooks são a
  explicação provável. Perguntar o que foi barrado antes da fase 1.
- **Os números são de uma pessoa e três dias.** Indicam direção, não o uso da equipe.
- **Não foi medido se o contexto do Tasks piora as respostas.** O plano reduz esse contexto de
  qualquer forma, e a comparação da fase 2 dá o primeiro dado sobre a memória.
- **Sem travas, o cuidado com Git depende do agente e do GitHub.** Repositório sem proteção na
  `main` fica mais exposto: conferir a proteção faz parte da instalação do método.
- **A base da equipe envolve dados da empresa.** Onde hospedar e quem aprova precisa de acordo
  com a equipe.
- **Windows:** o envio em segundo plano e o estado da sessão novos ainda não rodaram em Windows
  real.
