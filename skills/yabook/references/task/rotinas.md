# Rotinas

A aba **Rotinas** da tela Uso e atividade mostra as de hoje, as da semana e as que ainda não
funcionam. Ela não agenda nem dispara nada: a agenda da pessoa, o aplicativo do agente ou um pedido
continuam iniciando cada rotina. Rotina não vira card.

| Pedido | Serviço |
| --- | --- |
| ver as rotinas | `rotina` |
| criar ou mudar | `rotina definir "<nome>" [--quando <regra>] [--quem pessoa\|pedido\|agente] [--onde <lugar>] [--situacao <situação>] [--nota <texto>] [--inicio <data>] [--marcada <data>] [--frente <frente>]`; o que não for informado continua igual |
| registrar uma vez | `rotina registrar "<nome>" --resultado <uma linha> [--falhou] [--pendente <texto>] [--decisao <texto>] [--tarefas @n ...] [--documento <endereço>] [--data "AAAA-MM-DD HH:MM"] [--itens <arquivo JSON>] [--rodada <id>]` |
| gravar o que foi conferido no agendador | `rotina disparo "<nome>" --onde windows\|claude\|github [--desligada] [--proxima "AAAA-MM-DD HH:MM"] [--data "AAAA-MM-DD HH:MM"]` |
| ver o que espera resposta | `rotina itens [<frente>\|pessoa]` |
| responder um item | `rotina decidir <id do item> --resposta aceito\|descartado\|depois [--nota <texto>]` |
| marcar como decidido | `rotina decidir <id da vez> [--resposta <texto>]`, ou o botão da aba |

- **Regra:** `todo-dia 07:00`, `qua 16:00`, `seg,ter 22:30-06:30`, `sab`,
  `a-cada 5min` (nunca acusa falta de registro) ou `entregas`. Sem horário definido, use `--quando ""`.
- **Por entregas:** vale para a `plan retro`. Usa o contador `tasks.retro`, e a última
  vez vem das revisões gravadas, sem registro manual.
- **Sem dia fixo:** `sem-dia` é para o que acontece quando surge assunto. A próxima vez só
  aparece com `--marcada "AAAA-MM-DD [HH:MM]"`, some depois da data e nunca atrasa.
- **Situação:** `ativa`, `desligada` (existe, falta ligar), `proposta` ou
  `encerrada` (sai da tela, guarda o histórico). Só a ativa acusa atraso, contado
  a partir de quando passou a valer.
- **Início:** com `--inicio`, a primeira vez é a partir dessa data, e nada atrasa antes.
- **Decisão:** `--decisao` aparece em "Precisa de você" até ser marcada como decidida, mesmo
  com a rotina encerrada.
- **Itens:** `--itens` recebe uma lista do que a vez trouxe. O tipo define o destino:
  - `achado`: `frente`, `texto` e `prova`; vai para a frente, ou para a +Rotinas se ela não estiver cadastrada.
  - `decisao`: `frente`, `prova`, `pergunta`, `sobre`, `recomendacao`, `se_sim` e, quando houver, `se_nao`,
    `tarefa` e `prazo`; vai para "Precisa de você".
  - `falha`: `texto` e, se algum dado pode se perder, `"risco": true`; vai para a +Rotinas.
- **Resposta do item:** respondido, não volta. `depois` sai do aviso e continua em `rotina itens`.
- **Repetido:** maiúsculas, acentos, espaços e pontuação final não contam. Na decisão valem `pergunta` e `sobre`.
  O que foi descartado como repetido fica contado na vez. Repetir `--rodada` não grava de novo.
- **Recusado:** não derruba os outros itens e vira aviso; o motivo nunca traz o texto digitado.
- **Aviso:** a frente vê os itens sem resposta no início da conversa. Duas falhas seguidas ou risco de
  perder dado viram um aviso só para a +Rotinas; vez sem novidade não aparece. Com a caixa do
  coordenador, são até três linhas; o risco não é cortado, e o que não couber vira contagem.
- **Documento confidencial:** `--documento <arquivo> --confidencial` copia o arquivo para a base
  confidencial desta máquina. Só o aviso de que ele existe e a máquina sincronizam.
- **Situações:** `Rodou atrasada` é a vez depois do fim da faixa ou, sem faixa, mais de 1 h depois do horário; `Falhou`
  vale mesmo tarde. Sem vez gravada, é `Aguardando registro` na tolerância e `Sem registro` depois dela, o que não
  prova que a rotina deixou de rodar. Sem hora marcada, nunca atrasa. A vez fica no horário previsto mais próximo; a da véspera só adianta o de logo depois.
- **Vai rodar:** só com o agendador ligado e conferido há até 26 h por `rotina disparo`; com conferência velha, no futuro, sem fuso ou ausente,
  `Marcada`; com `--desligada`, `Desligada no computador`. O Tasks não lê agendador nenhum.
- **Calendário:** `GET /api/calendario`; o formato está no topo de `calendar_data.py`.
- O resultado sincroniza: escreva sem dados confidenciais. Termo
  confidencial, e-mail, senha, documento pessoal e caminho local são recusados.

Os registros ficam em `rotinas/<máquina>.jsonl`, somente acréscimo.
