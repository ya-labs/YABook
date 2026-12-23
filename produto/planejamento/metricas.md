# Métricas do YABook

Planejado em 11/12/2026 ([issue #513](https://github.com/ya-labs/YABook/issues/513),
[sessão](../sessoes/2026-12-11-metricas-do-yabook.md)). O andamento das
entregas fica no GitHub.

## Objetivo

Medir o efeito das melhorias do YABook (plugin, memória, Tasks e extensão) e
revisar periodicamente o que funciona como pretendido, para propor alternativas
ao que não funciona.

## Princípio

Medir só o que muda uma decisão e sai automático. Métrica que depende de
registro manual ou tem coleta cara fica de fora.

## Linha de base de 11/12/2026

- 256 tarefas, sem contar perguntas: 10 com anexo, 4 com anotação e 2 com link.
  Só 4 das 223 concluídas têm algum material.
- Nenhuma tarefa com memória vinculada.
- Size em 220 tarefas, fatores em 29 e 4 reestimativas, sem medida de acerto.
- Relatório de conclusão em 93 das 223 concluídas.
- Memória injetada em 11/12, na máquina do trabalho: 40 registros injetados e
  2 marcados como usados.
- O aprendizado de memória gera commits `aplica memória`, mas nenhuma métrica
  os conta.
- O log do hook é local por máquina e não registra o uso de comandos `$yabook`.

O que tem gancho automático no fluxo funciona (horas, rodadas, relatório). O
que depende de o agente lembrar quase não acontece (anexos, memória vinculada,
calibração do Size).

## Decisões

- Painel no núcleo do YABook (`yabook metricas`) e aba Métricas no Tasks, com
  as seções Tarefas, Memória, Plugin, Tokens e Comandos.
- Métricas versionadas: um resumo diário por máquina em
  `metricas/AAAA-MM-<máquina>.jsonl` no repositório do Tasks, só com contagens.
  O log bruto continua local. O painel filtra ou soma as máquinas.
- O hook registra o nome e a data de cada comando `$yabook`.
- Toda issue tem medidor, inclusive Size 1, com custo conforme o tipo:
  - correção: a reincidência de `fix` nos mesmos arquivos em 30 dias, calculada
    sem nada a declarar;
  - adoção: o uso depois da entrega;
  - antes e depois: uma métrica numérica.

  O indicador vem de uma lista pronta, pelo assunto do card, e a retro o mede
  sozinha 7 dias antes e depois do merge; correção não recebe indicador.
- Memória: medir o aprendizado (propostas criadas, aplicadas e rejeitadas,
  automáticas ou pedidas), gravar máquina e host na proposta e melhorar a
  detecção de registro usado.
- Revisão com `$yabook plan retro` a cada 50 PRs integrados, com pelo menos 3
  dias desde a anterior (#701). Cada revisão
  fica em `produto/revisoes/` com a marca de cobertura (última issue e data
  avaliadas); a próxima começa dela. A rota e o modelo foram definidos na onda
  2, e a [primeira revisão](../revisoes/2026-12-12-retro.md), de 12/12, cobriu
  do PR #390 ao #560; a onda 4 só automatiza o que for repetitivo.
  `plan review` continua revisando a coerência de um plano.

## O que medir

| Área | Métricas |
|---|---|
| Tasks | horas capturadas contra manuais e sem tarefa; fichas geradas e confirmadas; tarefas com pai; Size contra horas por faixa e reestimativas; relatório de conclusão; anexos, anotações e links; perguntas abertas e tempo de resposta; rodadas por tarefa; sessões sem tarefa ativa; issues com card e cards duplicados; eventos do quadro pendentes de análise |
| Memória | taxa de uso e precisão@k; aprendizado por semana; propostas pendentes e rejeitadas; problemas acumulados e faxinas; tarefas com memória vinculada; revisão após mudança de contrato |
| Plugin e fluxo | bloqueios dos hooks por regra e bloqueios seguidos de pedido; latência; tokens por rota, por turno e por entrega, estimados e reais; tempo da issue ao merge e CI com falha; falhas de sync por motivo; releases automáticas; tamanho médio das respostas; uso de comandos |
| Extensão | rodadas capturadas pelo diff e falhas de captura |
| Transversais | comportamento espontâneo ou pedido; adoção de comando ou campo novo; correções da pessoa ao agente nos transcripts; regras da skill sem efeito observado; custo da própria medição |

Ficam de fora: descrição obrigatória (o validador já garante), dependências,
divergência do espelho no Project, contratos corrigidos depois de criados,
painel Agora e "marcar revisado", a telemetria antiga (#65 a #69) e o uso das
visões do site.

## Ondas

1. **Coleta:** resumo diário versionado, log de comandos, tokens reais dos
   transcripts, bloqueios e latência dos hooks, aprendizado de memória e origem
   espontânea ou pedida.
2. **Painel:** `yabook metricas` e aba Métricas no Tasks, com filtro por máquina,
   e a definição do `plan retro` (referência da rota e modelo em
   `produto/revisoes/`); a primeira revisão roda ao fim desta onda.
3. **Medidores:** medidor por issue, tempo da issue ao merge, aderência ao fluxo,
   Size contra horas, aprendizado automático e detecção de memória usada.
4. **Efeito:** memória vinculada automaticamente e ganchos de anexo e anotação,
   comparados com a linha de base; automação do `plan retro`.

As melhorias de comportamento só entram na onda 4, depois da linha de base, para
que o efeito de cada uma apareça nos números.
