# Plano do dia e limite de uso

O planejamento acontece na conversa; o topo da tela **Semana** só mostra. Nada
aqui bloqueia trabalho.

| Pedido | Serviço |
| --- | --- |
| ver | `plano [--data <dia>]` |
| planejar ou mudar o dia | `plano dia --item @n [--item @m] --parada <texto> [--data <dia>]`: até três cards |
| esvaziar o dia | `plano dia --limpar` |
| registrar leitura de uso | `plano uso --provedor claude --usado <percentual> --renova "AAAA-MM-DD HH:MM"` |

- `--item` substitui a lista inteira; o campo não informado continua como está.
- **Codex:** lido das sessões locais, sem registro manual.
- **Claude:** ao planejar o dia, registre o percentual semanal de todos os
  modelos que o aplicativo informar (`get_usage` no desktop). Sem essa fonte, não
  registre: nunca estime nem grave 0.
- A renovação é a do provedor, convertida para o fuso desta máquina. Depois dela,
  o percentual antigo deixa de aparecer até a próxima leitura.

Os registros ficam em `plano/<máquina>.jsonl` e chegam às outras pelo sync; vale
o mais recente. O ponto de parada com termo confidencial é recusado.
