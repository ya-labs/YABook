# Lembretes do YABook Tasks

Pendência que depende de arquivo, base ou ambiente de outra máquina vira
lembrete para ela: `task lembrete add --texto <recado> --destino maquina:<nome>
--origem agente [--tarefa <origem>]`. Em `automatic`, crie sem pedir autorização.
Um destino por lembrete: `maquina:<nome|qualquer>` (início de sessão),
`tarefa:<id>` ou `epico:<id>` (ao iniciar ou retomar o item; o épico vale para os
filhos), `agente:$n` (próxima interação do chat vinculado ao agente, em Claude
ou Codex; com número repetido, `agente:$n@máquina`; `agente:<provedor>` ainda
vale para qualquer conversa do provedor) ou
`conversa:<provedor>:<id>` (só nessa conversa e na que o aplicativo pôs no lugar dela). Prefira `agente:$n` a `conversa:`
quando a frente puder trocar de chat. `--data` adia o aviso em todos os destinos,
até o início do dia ou a hora informada, no fuso desta máquina; `--tarefa` só
informa a origem. Sem vínculo confirmado, o lembrete fica pendente.

Ao receber lembretes no contexto, avise a pessoa na primeira resposta sem trocar
o **Próximo passo**. `task lembrete ler <id>` registra a leitura e mantém a
pendência; `task lembrete concluir <id>` encerra os avisos em todas as máquinas
após o sync. `task lembrete list [--todos]` consulta.

| Pedido | Serviço |
| --- | --- |
| criar | `lembrete add --texto --destino [--data "AAAA-MM-DD [HH:MM]"] [--tarefa <id\|@n>] [--origem agente\|pedido]` |
| consultar | `lembrete list [--todos]`: pendentes, os desta máquina e os ainda não entregues; `--todos` inclui concluídos |
| ler | `lembrete ler <id>`: registra a leitura, mantém a pendência |
| concluir | `lembrete concluir <id>`: encerra os avisos em todos os destinos |

Os eventos ficam em `lembretes/<máquina>.jsonl` no repositório de tarefas, um
arquivo por máquina, e chegam às outras pelo sync. As métricas guardam só
contagens ([métricas](metricas.md)).

## Quadro

O sino no cabeçalho conta os lembretes elegíveis nesta máquina: os da máquina
(própria ou qualquer), de tarefa, de épico e de agente; os exclusivos de conversa
ficam fora. O de agente de outra máquina (`$n@máquina`) aparece na lista, sem contar
nem avisar. Lembrete novo gera aviso na tela ao abrir o quadro, ou na hora marcada
com ele aberto, e, com permissão
dada no próprio sino, notificação do sistema. A lista agrupa por destino, abre o
item vinculado e permite marcar como lido ou concluir; o painel da tarefa ou do
épico de destino mostra os seus. As métricas contam avisos, aberturas pelo sino,
conclusões pelo quadro e a resposta à permissão.
