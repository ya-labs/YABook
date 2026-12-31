# Métricas do YABook

`metricas [dias] [máquina]` mostra o painel das métricas, somente leitura:

```text
python3 <skill>/scripts/yabook_metricas.py [--dias 7] [--maquina M] [--atualizar] [--json]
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

`python3 scripts/yabook_memory_metric.py {escondido|conversas|inicio} --codigo <repositório> --saida <arquivo>`
roda o hook dessa pasta, sem modelo e num estado isolado, e imprime só contagens:
`escondido` (pedido gerado do registro sem as palavras do título, mais pedidos sem registro),
`conversas` (replay das mensagens e dos fontes abertos de conversas reais) e `inicio` (memória do início por
projeto). `comparar --antes a.json --depois b.json` mostra o que mudou entre duas versões do código. A ligação
entre pedido e registro é por palavras; o que depende de julgamento fica para revisão com modelo maior.
`commits --pacotes <n> ...` lê do log local quantos commits de issue tiveram corpo, com e sem a regra entregue antes
(#939); pacote, `bypass` e commit sem issue permitem corpo e aparecem à parte.

## Nota do Revisor

Ao decidir o conserto de um apontamento de revisão de PR, o coordenador anota o desfecho; nada é gravado sozinho:

```text
python3 <skill>/scripts/yabook_revisao.py anotar --pr N --item K --gravidade grave|menor|estilo --desfecho confirmado|falso|sem-prova|passou [--prova teste|conserto|depois] [--sha X] [--substituir]
python3 <skill>/scripts/yabook_revisao.py veredito --pr N --sha <40 caracteres> --resultado passou|barrou --barram N [--substituir]
python3 <skill>/scripts/yabook_revisao.py nota [--dias 30 | --tudo] [--pr N]
```

- Grava só os campos em `revisao.jsonl`, ao lado do `config.json`; `--arquivo` (antes do subcomando) vence
  `YABOOK_REVISAO`, e os dois trocam o arquivo. Reanotar um PR e item com outro desfecho
  ou outra gravidade exige `--substituir`. `--prova depois` só vale com `passou`.
- Nota: 4 × graves confirmados + 0,5 × menores confirmados − 0,3 × falsos − 5 × graves que passaram; estilo vale 0.
  `passou` é o grave achado depois do merge. `sem-prova` aparece à parte e não entra.
- `veredito` anota à mão se a revisão de um commit liberou ou barrou o PR, quando o hook não leu a [linha do
  revisor](task/metricas.md); leva `origem: mao` e não muda a nota.
