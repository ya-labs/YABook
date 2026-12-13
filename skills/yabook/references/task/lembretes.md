# Lembretes do YABook Tasks

Pendência que depende de arquivo, base ou ambiente de outra máquina vira
lembrete para ela: `task lembrete add --texto <recado> --destino maquina:<nome>
--origem agente [--tarefa <origem>]`. Em `automatic`, crie sem pedir autorização.
Um destino por lembrete: `maquina:<nome|qualquer>` (início de sessão),
`tarefa:<id>` ou `epico:<id>` (ao iniciar ou retomar o item; o épico vale para os
filhos), `agente:<nome>` (próxima interação do agente, em qualquer conversa) ou
`conversa:<provedor>:<id>` (só nessa conversa). `--data` adia o aviso; `--tarefa`
só informa a origem. Sem vínculo confirmado, o lembrete fica pendente.

Ao receber lembretes no contexto, avise a pessoa na primeira resposta sem trocar
o **Próximo passo**. `task lembrete ler <id>` registra a leitura e mantém a
pendência; `task lembrete concluir <id>` encerra os avisos em todas as máquinas
após o sync. `task lembrete list [--todos]` consulta.

| Pedido | Serviço |
| --- | --- |
| criar | `lembrete add --texto --destino [--data AAAA-MM-DD] [--tarefa <id\|@n>] [--origem agente\|pedido]` |
| consultar | `lembrete list [--todos]`: pendentes e os desta máquina; `--todos` inclui concluídos |
| ler | `lembrete ler <id>`: registra a leitura, mantém a pendência |
| concluir | `lembrete concluir <id>`: encerra os avisos em todos os destinos |

Os eventos ficam em `lembretes/<máquina>.jsonl` no repositório de tarefas, um
arquivo por máquina, e chegam às outras pelo sync. As métricas guardam só
contagens ([métricas](metricas.md)).
