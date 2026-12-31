# Uso das contas do Claude

Ao fim de cada resposta, o hook soma os tokens novos da conversa e dos subagentes
na conta conectada, corrige pela leitura real e avisa pelo sistema do computador.
A cada 15 minutos de uso, ou 5 perto de um limite, ele pede a leitura real ao Claude Code.
Só informa: não bloqueia nem troca de conta. **Não confira o uso a cada mensagem**;
consulte quando a pessoa perguntar ou ao planejar.

| Pedido | Serviço |
| --- | --- |
| ver uso, renovação, meta do dia e conta a usar | `uso` |
| ver quem trabalha agora, memória livre, janelas e quantos agentes cabem | `python3 <skill>/scripts/yabook_estado.py [--json]`, sem abrir os arquivos da fila |
| ler agora o valor real da conta conectada | `uso atualizar` |
| nomear a conta conectada, uma vez | `uso conta --conta <nome> [--primeiro ou --reserva]` |
| nomear outra conta já vista | `uso conta --conta <nome> --id <item de sem_nome>` |
| registrar leitura real ou renovação | `uso leitura --conta <nome> [--usado <%>] --renova "AAAA-MM-DD HH:MM" [--usado-5h <%> --renova-5h "AAAA-MM-DD HH:MM"]` |
| calibrar pelo histórico, uma vez | `uso calibrar` (só onde há o aplicativo desktop) |
| medir o erro da estimativa e a idade da leitura nos avisos | `uso erro [--dias 7]` |
| anular recusa de limite gravada também na conta que não a recebeu | `uso copias --previa` e depois `uso copias` |

- **Ordem:** contas `primeiro` vão até 100%; a `reserva` (padrão: Claude pessoal)
  tem meta do dia e avisos em 75% e 90%. A troca depende só do limite.
- **Leitura real:** vem do comando `/usage` do Claude Code, que não gasta mensagem, e traz a
  renovação. O histórico do aplicativo desktop e a recusa por limite completam. Ela vale só para a
  conta do login desta máquina; em outra, registre a que a pessoa informar. Nunca estime uma leitura.
- **Avisos:** limite e meta só avisam pela leitura real, nunca pela estimativa.
- **Estados:** `real`, `estimado` ou `sem_dados`; nunca trate `sem_dados` como 0%.
  Renovação `aproximada` foi deduzida da queda do percentual: peça a hora certa.
- **Fora do alcance:** uso em nuvem, celular ou em máquina sem o plugin só entra
  na leitura real seguinte.

Os registros ficam em `plano/` e chegam às outras máquinas pelo sync. `uso` tem o
formato que a tela Uso e atividade lê; não crie outra leitura.
