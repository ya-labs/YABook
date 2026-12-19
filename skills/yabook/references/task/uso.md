# Uso das contas do Claude

Ao fim de cada resposta, o hook soma os tokens novos da conversa e dos subagentes
na conta conectada, corrige pela leitura real e avisa pelo sistema do computador.
Só informa: não bloqueia nem troca de conta. **Não confira o uso a cada mensagem**;
consulte quando a pessoa perguntar ou ao planejar.

| Pedido | Serviço |
| --- | --- |
| ver uso, renovação, meta do dia e conta a usar | `uso` |
| nomear a conta conectada, uma vez | `uso conta --conta <nome> [--primeiro ou --reserva]` |
| nomear outra conta já vista | `uso conta --conta <nome> --id <item de sem_nome>` |
| registrar leitura real ou renovação | `uso leitura --conta <nome> [--usado <%>] --renova "AAAA-MM-DD HH:MM" [--usado-5h <%> --renova-5h "AAAA-MM-DD HH:MM"]` |
| calibrar pelo histórico, uma vez | `uso calibrar` (só onde há o aplicativo desktop) |
| medir o erro da estimativa | `uso erro [--dias 7]` |

- **Ordem:** contas `primeiro` vão até 100%; a `reserva` (padrão: Claude pessoal)
  tem meta do dia e avisos em 75% e 90%. A troca depende só do limite.
- **Leitura real:** vem sozinha do histórico do aplicativo desktop e da recusa por
  limite. Onde não há aplicativo, como no VS Code, registre a que a pessoa informar
  ou a de `get_usage`, sempre na conta conectada. Nunca estime uma leitura.
- **Estados:** `real`, `estimado` ou `sem_dados`; nunca trate `sem_dados` como 0%.
  Renovação `aproximada` foi deduzida da queda do percentual: peça a hora certa.
- **Fora do alcance:** uso em nuvem, celular ou em máquina sem o plugin só entra
  na leitura real seguinte.

Os registros ficam em `plano/` e chegam às outras máquinas pelo sync. `uso` tem o
formato que a tela Semana lê; não crie outra leitura.
