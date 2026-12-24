# Rotinas

A aba **Rotinas** da tela Semana mostra as de hoje, as da semana e as que ainda não
funcionam. Ela não agenda nem dispara nada: a agenda da pessoa, o aplicativo do agente ou um pedido
continuam iniciando cada rotina. Rotina não vira card.

| Pedido | Serviço |
| --- | --- |
| ver as rotinas | `rotina` |
| criar ou mudar | `rotina definir "<nome>" [--quando <regra>] [--quem pessoa\|pedido\|agente] [--onde <lugar>] [--situacao <situação>] [--nota <texto>] [--inicio <data>] [--marcada <data>]`; o que não for informado continua igual |
| registrar uma vez | `rotina registrar "<nome>" --resultado <uma linha> [--falhou] [--pendente <texto>] [--decisao <texto>] [--tarefas @n ...] [--documento <endereço>] [--data "AAAA-MM-DD HH:MM"]` |
| marcar como decidido | `rotina decidir <id da vez> [--resposta <texto>]`, ou o botão da aba |

- **Regra:** `todo-dia 07:00`, `qua 16:00`, `seg,ter 22:30-06:30`, `sab` ou
  `entregas`. Sem horário definido, use `--quando ""`.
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
- **Documento confidencial:** `--documento <arquivo> --confidencial` copia o arquivo para a base
  confidencial desta máquina. Só o aviso de que ele existe e a máquina sincronizam.
- **Sem registro** e **atraso** querem dizer que falta o registro, e não que a rotina deixou de rodar.
- O resultado sincroniza: escreva sem dados confidenciais. Termo
  confidencial, e-mail, senha, documento pessoal e caminho local são recusados.

Os registros ficam em `rotinas/<máquina>.jsonl`, somente acréscimo.
