# Tela Uso e atividade

Três abas: **Hoje**, que abre primeiro, **Atividade** e [**Rotinas**](rotinas.md).

- **Hoje:** sete dias a partir de hoje. No dia escolhido, os [lembretes](lembretes.md) e as rotinas da
  pessoa com hora, os cards que vencem e o que não tem hora, nesta ordem; ao lado, as rotinas do agente.
  O atrasado só aparece em hoje. Rotina da pessoa com registro de feita sai da lista.
- **Pôr uma tarefa neste dia** dá o prazo a um card sem data ou cria um card, com frente opcional.
  Desfazer tira o prazo ou arquiva o criado; se alguém mexeu no card depois, nada muda.
- **Calendário** é outra tela, com o mês.

## Limites de uso

Nenhuma aba mostra as metas; o uso da semana e de 5 horas fica no painel Agentes. `task plano`
diz quanto a pessoa usou, até quanto pode ir hoje e o que pegar agora. Nada aqui bloqueia trabalho.

| Pedido | Serviço |
| --- | --- |
| ver hoje, ou `<dia>`, e os sete dias seguintes | `plano [--data <dia>]` |
| registrar uso | `plano uso --conta <nome> --usado <percentual> --renova "AAAA-MM-DD HH:MM" [--usado-5h <percentual> --renova-5h "AAAA-MM-DD HH:MM"]` |
| mudar as contas | `plano adicionar-conta --conta <nome>` ou `remover-conta --conta <nome>` |
| mudar os limites | `plano limites [--conta <conta>] [--desenvolver 75] [--maximo 90]` |

- **Não há tarefa por dia.** A ordem do trabalho fica no plano da [frente](frentes.md);
  prazo fica no card; reunião é [lembrete](lembretes.md) com data. O serviço lê os três.
- **Pegar agora:** o primeiro card de cada plano que ainda não começou, sem espera nem
  dependência aberta. Entre os planos vale a [prioridade](prioridade.md) calculada. É recomendação.
- **Do plano e fora do plano:** cards concluídos, contados sozinhos, também em
  `yabook metricas`. Serve à retrospectiva; card fora do plano não é erro.
- **`até X%` do dia:** a conta gasta primeiro sobe 35% por dia desde a renovação; sem leitura, aparece
  "usar primeiro". Nas outras, o que falta para 94% no começo do dia é dividido até a manhã da
  renovação; os 6% de garantia vão até a hora dela. Se a data da renovação mudar, as metas mudam.
- **Leitura antiga:** passada meia hora, diga a hora dela. Depois da renovação, o percentual some.
- **Codex:** semana e 5 horas lidas das sessões locais, sem registro manual. O aplicativo dele mostra quanto
  falta; fale assim com a pessoa. `--usado` continua sendo o usado (100 menos o que falta).
- **Claude:** a [leitura](uso.md) vem sozinha. Só registre a que a pessoa informar; nunca estime nem use 0.

Os registros ficam em `plano/<máquina>.jsonl` e chegam às outras pelo sync.
