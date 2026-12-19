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
  no máximo três observações que mudem uma decisão (ex.: latência alta, comando
  refeito em seguida, memória injetada e pouco usada).
- Sem Tasks configurado, informe que as métricas dependem dele (`task init`).
- A aba Métricas da tela Análises do Tasks mostra o mesmo agregado; a aba Revisões mostra as `plan retro`.

## Métrica da memória

`python scripts/yabook_memory_metric.py {escondido|conversas|inicio} --codigo <repositório> --saida <arquivo>`
roda o hook dessa pasta, sem modelo e num estado isolado, e imprime só contagens:
`escondido` (pedido gerado do registro sem as palavras do título, mais pedidos sem registro),
`conversas` (replay das mensagens e dos fontes abertos de conversas reais) e `inicio` (memória do início por
projeto). `comparar --antes a.json --depois b.json` mostra o que mudou entre duas versões do código. A ligação
entre pedido e registro é por palavras; o que depende de julgamento fica para revisão com modelo maior.
`commits --pacotes <n> ...` lê do log local quantos commits de issue tiveram corpo, com e sem a regra entregue antes
(#939); pacote, `bypass` e commit sem issue permitem corpo e aparecem à parte.
