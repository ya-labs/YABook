# Sessão de planejamento — métricas do YABook

Data: 2026-12-11
Rastreabilidade: [issue #513](https://github.com/ya-labs/YABook/issues/513)

## Contexto

A pessoa investiu em melhorias no YABook e pediu uma análise das mudanças
recentes e do ecossistema, sem o YABook Desktop, que foi descontinuado. Ela cria
ferramentas e ajusta o próprio fluxo com frequência e quer avaliar essas
melhorias periodicamente. Suspeitava que anexos e anotações nas tarefas,
memória vinculada, calibração automática do Size e aprendizado de contratos não
funcionavam. Os dados confirmaram: só 4 das 223 tarefas concluídas têm material,
nenhuma tem memória vinculada e não há medida de acerto do Size. Também faltava
medir o aprendizado de memória e o uso de comandos.

A sessão produziu ainda quatro entregas de processo, que serviram de primeiro
uso do novo fluxo:

- [#506](https://github.com/ya-labs/YABook/issues/506): o `plan` registra o
  planejamento numa tarefa do Tasks.
- [#510](https://github.com/ya-labs/YABook/issues/510): o planejamento fica numa
  anotação, porque a trava de prévia barrou o anexo.
- [#474](https://github.com/ya-labs/YABook/issues/474): os testes do Windows
  saíram do CI, que atrasavam as entregas.
- [#515](https://github.com/ya-labs/YABook/issues/515): a criação de issue
  reaproveita a tarefa equivalente, e a tarefa de planejamento deixa de ser
  épico; as issues do ciclo ficam sob um épico próprio.

## Decisões aprovadas

- Medir só o que muda uma decisão e sai automático.
- Painel `yabook metricas` com aba no Tasks: Tarefas, Memória, Plugin, Tokens e
  Comandos.
- Métricas versionadas por máquina no repositório do Tasks, só com contagens,
  para consultar casa e trabalho de qualquer uma.
- Registrar o nome e a data de cada comando `$yabook`. O custo é desprezível.
- Medidor em toda issue, inclusive Size 1, com custo conforme o tipo; correção
  se mede pela reincidência, sem declarar nada.
- Revisão periódica `$yabook plan retro`, documentada com marca de cobertura e
  sem frequência fixa: a pessoa dispara quando achar pertinente.
- Cortes e acréscimos da lista de métricas, registrados em
  [Métricas do YABook](../planejamento/metricas.md).
- Quatro ondas: coleta, painel, medidores e efeito. Mudanças de comportamento
  só depois da linha de base.
- O ciclo de tokens previsto no roadmap entra na onda de coleta.

## Hipóteses não decididas

- Os commits de memória de 11/12 sem registro no hook desta máquina vieram da
  outra máquina ou do Codex. As propostas não gravam a origem.
- A detecção de memória usada subestima o uso real.

## Pendências

- Criar as issues da onda de coleta com `$yabook do plan roadmap`.

## Impactos

- Novas capacidades no hook, na CLI do Tasks e no repositório de dados do Tasks
  (`metricas/`).
- O contrato de issue ganha o campo `Como medir`.
