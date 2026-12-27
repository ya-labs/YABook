# `$yabook metricas`

Mostra o painel das métricas do YABook: tarefas, memória, plugin, tokens e
comandos, somados dos resumos diários de todas as máquinas.

## Quando usar

- Para ver se as melhorias do YABook estão funcionando como pretendido.
- Antes de um `plan retro`, para conferir os números do período.
- Para comparar o uso entre as máquinas de casa e do trabalho.

## Altera alguma coisa?

Não. Só lê os resumos de `metricas/` no repositório do Tasks. Com
`--atualizar`, recalcula os resumos recentes desta máquina, que vão no próximo
sync do Tasks.

## Sintaxe

```text
$yabook metricas
$yabook metricas 30
$yabook metricas trabalho
```

- Sem argumentos, mostra os últimos 7 dias de todas as máquinas.

## Exemplos

```text
$yabook metricas
$yabook metricas 14
$yabook metricas casa
```

- Painel da última semana, somando todas as máquinas.
- Painel das últimas duas semanas.
- Só os números da máquina `casa`.

## Relacionados

- `task`: o quadro do Tasks também tem a tela Análises, com as abas Métricas, Revisões e Testes.
- `memory`: `memory usage` detalha o uso e o aprendizado da memória.
- `plan`: `plan retro` revisa as melhorias a partir destas métricas.
