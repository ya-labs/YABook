---
name: cards
description: Cards, fila e número do agente do YABook. Use para criar, pegar, atualizar e concluir um card, ver a fila ou saber qual é o $n da conversa.
---

# Cards e fila

Comandos: `yabook.py cards`, no caminho informado no início da conversa. A saída é JSON.

- `fila`: o que começar. `add --tipo tarefa --titulo "..."`: card novo. `show @n`: o card inteiro.
- `start @n`: assume o card nesta conversa. `edit @n --coluna concluido`: conclui.
- `agente lista` e `agente atual`: o `$n` de cada conversa, criado na primeira resposta com card.

Formato dos campos: [card](references/task/card.md). Hierarquia: [épicos](references/task/epicos.md).
