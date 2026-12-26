# Retomar entre agentes

Ao fim de cada resposta, o hook grava na tarefa ativa uma rodada em
`rodadas/<tarefa>/<máquina>.jsonl`: agente, modelo (quando o host
informa), conversa, máquina, horário, resultado, próxima etapa e hashes curtos dos comandos de ação do turno, para
medir retrabalho após a troca. O registro sincroniza com as tarefas; o caminho da
transcrição vale só na máquina de origem. Tarefa concluída ou arquivada não
recebe rodadas.

Quando a última rodada veio de outra conversa ou agente, o primeiro prompt traz
um aviso único com resultado e próxima etapa. Mensagens na mesma conversa não
injetam nada. Rode `task retomar <id>` só se precisar do contexto: ele não usa
IA, lê as últimas mensagens das conversas disponíveis e informa as que ficaram
em outra máquina.

`task retomar <id> [--rodadas N] [--mensagens N]` devolve o card, as rodadas
recentes e o fim das conversas disponíveis nesta máquina.

No quadro, o card mostra o agente e o estado da conversa mais recente das
últimas 12 horas (trabalhando, precisa de você, aguardando ou trabalhou) com o
tempo relativo. A ficha lista as rodadas por conversa e copia o mesmo contexto
em Markdown. O estado "trabalhando" vem do turno local e só aparece na máquina
do chat.

## Agentes `$n`

Um agente é a frente de trabalho de um chat: a primeira rodada de uma conversa
cria o `$n` com a tarefa ativa como frente, e as rodadas seguintes acumulam as
tarefas tocadas, inclusive ajustes fora da frente. O número é permanente e o
registro fica em `agentes/<máquina>-<n>.json`, sincronizado. Claude e Codex
usam o mesmo `$n`; o provedor é só rótulo de cada chat.

- `task agente lista [--todos]`: agentes ativos, do mais recente; mostra números repetidos.
- `task agente atual`: o agente desta conversa.
- O número é um só: `$n` (desenvolvedor), `%n` (coordenador) e `>n` (Orquestrador) levam ao mesmo agente. No
  terminal, use `>n` sempre entre aspas; sem elas o resultado vai para um arquivo.
- `task agente vincular $n`: este chat assume `$n`, com a frente como tarefa
  ativa; o agente criado sozinho para o chat é mesclado. Avisa quando outro chat
  usou `$n` nas últimas 2 horas.
- `task retomar $n` (ou `task agente retomar $n`): frente, tarefas recentes,
  últimas linhas do Registro, rodadas e achados, sem depender da transcrição.
  Agente dono de [frente](frentes.md) retoma pelo plano dela.
- `task agente achado $n --texto ... [--tarefa @n] [--impacto ...] [--destino @n|nova]`:
  registra o que apareceu fora da frente, com origem (a frente, por padrão),
  impacto e destino sugerido. Vira tarefa só quando a pessoa decidir.
- `task agente achados [$n]`: pendentes de triagem, de todos os agentes ativos
  ou de um. `task agente triar $n --achado <id> --resultado tarefa|anexado|descartado
  --motivo ... [--tarefa @n]` registra a decisão da pessoa; tarefa e anexado
  exigem o item. O `retomar` mostra só os pendentes.
- `task agente frente $n --tarefa @n` e `task agente concluir $n`. Com a frente
  concluída, o hook sugere a troca uma vez; só a pessoa decide.

Ao concluir a tarefa ativa, a conversa volta ao épico em que estava; se ele
fechou ou não havia, segue para o épico da tarefa.

Ao trocar de provedor, rode `task agente lista`, abra um chat por agente ativo
que vai continuar e rode `task agente vincular $n` em cada um.

O título do chat é `<código> <atividade>` da tarefa ativa da conversa; sem ela, do
épico ou da frente do agente. Sem código, só a atividade. É aplicado no prompt
seguinte à criação, ao vínculo ou à troca de tarefa. No Claude, pelo
`sessionTitle` do hook; no Codex, pelo `thread/name/set` do app-server, em
segundo plano. Nome dado pela pessoa é preservado.

No aplicativo do Claude, o nome recebe o `$n` do agente na frente, e nome já dado
é mantido, inclusive em conversa de chamado. O agente nasce na mensagem que pede
trabalho numa tarefa aberta ou ao assumir uma. O aplicativo ignora o hook em nome
dado por outro agente ou pela pessoa: nesse caso o YABook pede uma vez ao agente
que use `set_session_title`.

Conversa que assume tarefa com demanda própria fica com o título desse chamado
até assumir outro: issue, branch, merge ou volta ao épico não o mudam, e um chat
renomeado volta ao nome do chamado no prompt seguinte.

Rodadas e eventos do quadro gravam `agente_id`; os eventos gravam também
provedor e conversa. O hook registra em `local/chamadas.jsonl` a conversa logo
antes de cada comando do Tasks; com duas conversas chamando no mesmo instante,
o evento fica sem autoria em vez de ganhar a errada.
