# Retomar entre agentes

Ao fim de cada resposta, o hook grava na tarefa ativa uma rodada em
`rodadas/<tarefa>/<máquina>.jsonl`: agente, conversa, máquina, horário,
resultado e próxima etapa. O registro sincroniza com as tarefas; o caminho da
transcrição vale só na máquina de origem.

Quando a última rodada veio de outra conversa ou agente, o primeiro prompt traz
um aviso único com resultado e próxima etapa. Mensagens na mesma conversa não
injetam nada. Rode `task retomar <id>` só se precisar do contexto: ele não usa
IA, lê as últimas mensagens das conversas disponíveis e informa as que ficaram
em outra máquina. Em sessão de prévia (somente leitura) a rodada não é gravada.

`task retomar <id> [--rodadas N] [--mensagens N]` devolve o card, as rodadas
recentes e o fim das conversas disponíveis nesta máquina.
