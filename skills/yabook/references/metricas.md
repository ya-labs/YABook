# Métricas do YABook

`metricas [dias] [máquina]` mostra o painel das métricas, somente leitura:

```text
python <skill>/scripts/yabook_metricas.py [--dias 7] [--maquina M] [--atualizar] [--json]
```

- Lê os resumos diários de `metricas/` no repositório do Tasks, de todas as
  máquinas ou de uma; `--atualizar` recalcula antes os dias desta máquina.
- Seções: Tarefas, Memória, Plugin, Tokens e Comandos. O que cada resumo
  contém está em [task/metricas.md](task/metricas.md).
- Mostre o texto do script como está, sem recalcular nem despejar o JSON; depois,
  no máximo três observações que mudem uma decisão (ex.: latência alta, regra
  que bloqueia e é liberada, memória injetada e pouco usada).
- Sem Tasks configurado, informe que as métricas dependem dele (`task init`).
- A aba Métricas da tela Análises do Tasks mostra o mesmo agregado; a aba Revisões mostra as `plan retro`.
