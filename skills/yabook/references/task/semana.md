# Planejamento da semana

A aba **Planejamento** da tela Semana mostra o que foi combinado na conversa.
Nada aqui bloqueia trabalho, e a pessoa pode mudar de foco quando quiser.

| Pedido | Serviço |
| --- | --- |
| ver a semana | `plano [--data <dia>]` |
| planejar um dia, inclusive futuro | `plano dia --fazer <texto ou "@n [texto]"> [--fazer ...] [--data <dia>]`: acrescenta, sem limite de quantidade |
| tirar um compromisso ou esvaziar | `plano dia --tirar <n>` ou `--limpar [--fazer ...]` |
| marcar como feito | `plano feito <n> [--data <dia>]` |
| marcar como não feito | `plano nao-feito <n> --motivo <texto> [--para <novo dia>]`; sem `--para`, sai do plano |
| desfazer a marcação | `plano reabrir <n>` |
| registrar uso | `plano uso --conta claude\|claude-empresa\|codex --usado <percentual> --renova "AAAA-MM-DD HH:MM"` |
| mudar os limites | `plano limites [--conta <conta>] [--desenvolver 75] [--maximo 90]` |

- `<n>` é a posição no dia. Só compromisso entra no plano; dia sem nenhum é válido.
- **Feito e não feito:** grave só com a confirmação da pessoa, mesmo que o card
  esteja concluído. Traga o que encontrou pronto e pergunte o resto.
- **Livre** vem da atividade capturada e nunca é digitado nem pede motivo.
- **Codex:** lido das sessões locais, sem registro manual.
- **Claude:** registre o percentual semanal de todos os modelos que o aplicativo
  informar (`get_usage` no desktop), na conta em uso; se não souber qual é,
  pergunte. Sem leitura, grave só `--renova`, se conhecida; nunca estime nem use 0.
- Acima do limite de desenvolvimento, só planejamento, conversa e trabalho
  urgente; acima do máximo, outra conta ou agente gratuito. É aviso, não trava.

Os registros ficam em `plano/<máquina>.jsonl` e chegam às outras pelo sync; vale
o mais recente de cada dia. Texto com termo confidencial é recusado.
