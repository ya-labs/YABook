# Planejamento da semana

A aba **Planejamento** da tela Semana mostra o que foi combinado na conversa.
Nada aqui bloqueia trabalho, e a pessoa pode mudar de foco quando quiser.

| Pedido | Serviço |
| --- | --- |
| ver hoje, ou `<dia>`, e os sete dias seguintes | `plano [--data <dia>]` |
| planejar um dia, inclusive futuro | `plano dia --fazer <texto ou "@n [texto]"> [--fazer ...] [--data <dia>]`: acrescenta, sem limite de quantidade |
| tirar um compromisso ou esvaziar | `plano dia --tirar <n>` ou `--limpar [--fazer ...]` |
| marcar como feito | `plano feito <n> [--data <dia>]` |
| marcar como não feito | `plano nao-feito <n> --motivo <texto> [--para <novo dia>]`; sem `--para`, sai do plano |
| desfazer a marcação | `plano reabrir <n>` |
| registrar uso | `plano uso --conta <nome> --usado <percentual> --renova "AAAA-MM-DD HH:MM" [--usado-5h <percentual> --renova-5h "AAAA-MM-DD HH:MM"]` |
| mudar as contas | `plano adicionar-conta --conta <nome>` ou `remover-conta --conta <nome>`; também na tela |
| mudar os limites | `plano limites [--conta <conta>] [--desenvolver 75] [--maximo 90]` |

- `<n>` é a posição no dia. Só compromisso entra no plano; dia sem nenhum é válido.
- **Feito e não feito:** grave só com a confirmação da pessoa, mesmo que o card
  esteja concluído. Traga o que encontrou pronto e pergunte o resto.
- **Trabalhado fora do plano** vem da atividade capturada e nunca é digitado nem pede motivo.
- **Ciclo:** fecha no dia da renovação do Claude pessoal (quarta, sem leitura) e recomeça no seguinte.
- **`até X%` do dia:** a conta gasta primeiro sobe 35% por dia desde a renovação; sem leitura, aparece
  "usar primeiro". Nas outras, o que falta para
  94% é dividido até a manhã da renovação; os 6% de garantia vão até a hora dela. Referência, não trava.
- **Codex:** semana e 5 horas lidas das sessões locais, sem registro manual. A tela mostra quanto falta, como
  o aplicativo dele; fale assim com a pessoa. `--usado` continua sendo o usado (100 menos o que falta).
- **Claude:** registre a semana (todos os modelos) e as 5 horas que o aplicativo
  informar (`get_usage` no desktop). Ele só informa a conta conectada na sessão; se não souber qual é,
  pergunte. Sem leitura, grave só `--renova`, se conhecida (sem a hora, só o dia); nunca estime nem use 0.
- Acima do limite de desenvolvimento, só planejamento, conversa e trabalho
  urgente; acima do máximo, outra conta ou agente gratuito. É aviso, não trava.

Os registros ficam em `plano/<máquina>.jsonl` e chegam às outras pelo sync; vale
o mais recente de cada dia. Texto com termo confidencial é recusado.
