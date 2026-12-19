# `$yabook observador`

Procura problemas do YABook em conversas que já aconteceram neste computador e
mostra até cinco, cada um com a prova.

## Quando usar

- Uma vez por semana, para descobrir o que deu errado sem ninguém reclamar.
- Depois de uma mudança grande no plugin.

## Altera alguma coisa?

Não. Só lê conversas, quadro, memória e GitHub. O relatório e o controle do que
já foi lido ficam numa pasta local, fora do repositório. Nada roda sozinho.

## Sintaxe

```text
$yabook observador
$yabook observador estado
$yabook observador avaliar A1 confirmado
```

- Conversas de outros projetos e de cards do trabalho ficam de fora.
- Cada achado passa por uma segunda conferência antes de aparecer.

## Exemplos

```text
$yabook observador
$yabook observador avaliar A2 descartado
```

- Faz uma rodada sobre o que é novo desde a última.
- Registra que o segundo achado não procede.

## Relacionados

- `metricas`: números de uso do YABook, sem ler conversas.
- `plan`: `plan retro` revisa as melhorias já entregues.
