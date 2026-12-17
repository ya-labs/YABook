# Sessão de planejamento — YABook para uso pela equipe

Data: 2026-12-17
Rastreabilidade: [issue #835](https://github.com/ya-labs/YABook/issues/835), épico
[#834](https://github.com/ya-labs/YABook/issues/834)

## Contexto

Um colega ativou o plugin e desistiu: não precisa da gestão de tarefas, teve o fluxo
atrapalhado e acha que o contexto do Tasks pode piorar as respostas do agente. Ele quer só a
memória, para compartilhar conhecimento de um projeto. A pessoa concorda que esse contexto
nunca foi otimizado, que as funções estão mal separadas e que os hooks hoje mais atrapalham
do que ajudam. A maior parte da equipe usa só o Claude.

## Decisões aprovadas

- Separar as funções é a primeira prioridade; mudar os hooks é a segunda.
- O trabalho fica em um épico documentado, com análise do YABook inteiro.

## Pendências

- Formato da separação, destino das travas, base de memória da equipe e suporte a Codex e
  Kilo. As opções e a recomendação estão em
  [YABook para uso pela equipe](../planejamento/yabook-para-equipe.md#decisões).
- Perguntar ao colega o que exatamente foi barrado.

## Impactos

- A suíte de testes grava bloqueios falsos na telemetria real. Os números de bloqueio da
  revisão de 14/12 precisam ser lidos com essa ressalva.
- Os épicos #598, #692 e #746 têm entregas que podem mudar, entrar no #834 ou ficar suspensas.
