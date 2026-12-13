# Uso de IA

Este guia define como a YA LABS usa assistentes de IA sem perder padrão, rastreabilidade ou responsabilidade técnica.

Use quando for pedir para IA criar issues, preparar PRs, alterar documentação, implementar tarefas ou revisar conformidade com o YABook.

## Princípios

- A IA deve consultar o repositório antes de assumir arquitetura, stack ou padrão.
- Em projetos YA LABS, a IA deve consultar o YABook quando a dúvida for sobre padrão organizacional.
- Mudanças relevantes devem manter rastreabilidade entre issue, branch, commit e Pull Request.
- A IA deve respeitar o padrão local do projeto.
- A IA não deve inventar formato quando já houver padrão documentado.
- Código gerado deve ser legível, simples e pronto para manutenção.
- Documentação gerada deve preservar fatos reais do projeto.
- O time continua responsável por revisar, validar e aprovar mudanças.

## Trava obrigatória de Git

Em projetos YA LABS, qualquer comando Git que altere estado local ou remoto
exige uma chamada explícita `$yabook do <ação>` ou `$yabook dev` dentro do
escopo de preparação e implementação da issue atual.

`dev` não autoriza commit, PR, merge ou release quando esses objetivos não
estiverem encadeados.

Um pedido direto fora da skill não autoriza criar ou trocar branch, preparar
arquivos, criar commit, usar stash, alterar histórico, criar tag, buscar,
integrar ou enviar alterações. A IA deve indicar o comando YABook necessário.

Inspeções somente leitura continuam permitidas para diagnóstico.

Antes de novas edições, a IA deve avaliar se as alterações pendentes formam um
bloco concluído, independente e reversível. Se a próxima mudança tiver outra
responsabilidade, deve propor um checkpoint antes de continuar.

`$yabook do` pode autorizar esse checkpoint quando houver uma única ação
contextual pendente. `$yabook continue` rejeita um checkpoint opcional e retoma
a solicitação original.

## Quando usar IA

Use IA para:

- escrever ou revisar documentação;
- preparar descrição de issues;
- preparar descrição de PRs;
- investigar bugs;
- explicar código existente;
- sugerir refatorações pequenas;
- gerar base inicial de arquivos repetitivos;
- revisar clareza, riscos e critérios de aceite.

## Quando ter cuidado

Tenha cuidado quando a tarefa envolver:

- alterações grandes de arquitetura;
- contratos de API ainda não definidos;
- dados sensíveis;
- regras de negócio críticas;
- mudanças em branch protegida;
- migrações, deploy ou comandos destrutivos.

Nesses casos, a IA deve ajudar a planejar e validar, mas a decisão precisa ser explícita do time.

## Padrão esperado de resposta

Em contexto de projeto, a IA deve:

- responder em português do Brasil;
- ser direta e prática;
- explicar o motivo técnico das decisões quando isso ajudar a revisão;
- evitar resposta genérica;
- entregar código completo quando a tarefa pedir implementação;
- sugerir mensagem de commit ao final quando alterar arquivos;
- informar validações feitas e limitações conhecidas.

## Modos de colaboração

Use modos para evitar prompts longos sobre a postura esperada da IA.

| Modo | Objetivo | Papel da IA |
| --- | --- | --- |
| `study` | Estudar um tema. | Ensinar com explicação progressiva, prática e perguntas de checagem. |
| `work` | Implementar uma tarefa real com orientação. | Guiar a pessoa usuária, revisar tentativas e evitar assumir a execução por padrão. |
| `prod` | Delegar a implementação. | Executar, validar e relatar a entrega dentro das autorizações existentes. |
| `auto` | Delegar execução contínua. | Implementar, validar e organizar commits sem confirmações intermediárias do método. |

`study`, `work` e `prod` mantêm as autorizações existentes. `auto` exige ativação
explícita e dispensa `do`, `bypass` e aprovação de checkpoints dentro do objetivo
delegado; preserve trabalho existente e permissões do ambiente. Push, merge de PR
e branch protegida entram no objetivo sem pedido separado. A ativação vale na conversa
do projeto atual até outro modo, sem persistência ou transferência para sessões.

`mode: work` indica mentoria de implementação. Ele não é o mesmo que o comando
operacional `$yabook dev`.

Em épicos ou sequências de issues, delegue frentes independentes em paralelo e
mantenha em sequência as que dependem de outra ou editam os mesmos arquivos.
O agente principal coordena e revisa a integração. Consulte o [padrão de
delegação a subagentes](../../skills/yabook/references/subagentes.md), inclusive
os limites de autorização e de herança do modo `auto`.

## Rastreabilidade

Toda mudança relevante deve se conectar ao fluxo:

```text
Demanda -> Issue -> Branch -> Implementação -> Commit -> Pull Request -> Merge
```

Se a IA identificar que não existe issue ou que a branch atual não combina com a mudança, deve avisar antes de editar ou registrar a exceção quando o usuário pedir para prosseguir.

`issue package` mantém descrição estável e genérica, sem lista de demandas ou
pendências. Pedidos orientam entregas, registradas em commits documentados e no
PR por merge commit. Em dupla, use a mesma branch por turnos. Issues e PRs não
contêm checklists, inclusive nos blocos para IA. Ajustes pontuais via `bypass`
dispensam issue e branch própria; ao final,
sugira mensagem e descrição em blocos separados, com motivo, alteração e exceção. Em `auto`, o
agente escolhe esse caminho sem exigir `bypass`. Consulte os padrões centrais.

## Contrato operacional obrigatório

Antes de criar ou alterar artefatos de projeto, a IA deve:

1. Ler o `AGENTS.md` local.
2. Consultar a documentação local relacionada à tarefa.
3. Consultar o YABook para padrões de GitHub, documentação, IA e condução de projeto.
4. Usar a estrutura existente do projeto.
5. Avisar quando houver divergência entre pedido, projeto e YABook.

Os formatos oficiais de issue, branch, commit e PR ficam em [Padrões rápidos](../padroes/padroes-rapidos.md). Labels, Project, `main`, `dev`, release e tags ficam em [Fluxo de trabalho com GitHub](../processos/fluxo-de-trabalho-github.md).

Não use variações locais salvo quando o projeto registrar a exceção.

## Uso econômico de contexto

Para tarefas bem descritas, a IA deve ler o mínimo necessário para executar com segurança.

Uma issue preparada para IA deve conter primeiro o que uma pessoa precisa ler rápido:

- resumo rápido;
- escopo curto;
- critérios de aceite objetivos.

Ao criar issues, a IA deve sugerir labels, `Size` e Project quando aplicável.

Em lotes de issues, cada issue deve ter labels e `Size`. Se uma issue ficar `Size 5`, a IA deve sugerir quebra em issues menores.

Contexto detalhado para IA deve ficar em `<details>` quando for útil:

- referências documentais;
- riscos ou cuidados;
- validação sugerida;
- decisões relevantes.

Quando a issue já tiver contexto suficiente, ela deve ser a fonte principal da implementação. A IA deve buscar documentação adicional somente para confirmar regras, contratos, arquitetura ou riscos que afetem a entrega.

Leitura ampla continua adequada quando a tarefa alterar documentação estrutural, processo, requisito, contrato, fluxo, arquitetura, ADR, RFC ou planejamento.

## Limite saudável

IA não substitui revisão técnica.

O uso correto é tratar a IA como uma parceira de execução e análise, não como fonte automática de verdade.

## Regra de escrita

Texto gerado por IA deve ser podado antes de virar padrão.

Mantenha apenas o que ajuda alguém a executar, revisar, decidir ou continuar o trabalho. Corte repetição, explicação genérica e validações óbvias que não mudam a execução.
