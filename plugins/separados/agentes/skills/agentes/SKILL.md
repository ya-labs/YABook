---
name: agentes
description: Frentes de trabalho do YABook com coordenador e desenvolvedor. Use para definir uma frente, ver a fila dela, assumir um papel ou devolver um card.
---

# Agentes por frente

Comandos: `yabook.py cards frente ...`, no caminho informado no início da conversa.

- `frente definir <nome> --agente $n --desenvolvedor novo`: cria a frente com os dois papéis.
- `frente incluir <nome> @n`, `frente fila <nome>` e `frente caixa <nome>`: plano, próximos cards e o que voltou.
- `frente continuar <nome> --papel desenvolvedor`: esta conversa assume o papel.
- `frente devolver <nome> @n --estado conferir --texto "..."`: devolve o card ao coordenador.

Contrato completo: [frentes](references/task/frentes.md).
