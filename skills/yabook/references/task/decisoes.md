# Decisões gravadas

Vale só para as frentes listadas em `tasks.decisoes_gravadas`, como `["+Tasks"]`. Sem a
lista, a tela Decisões continua lendo a pergunta no fim do chat.

Grave cada decisão que espera pela pessoa, junto de outro comando da mesma rodada:

```bash
python3 scripts/yabook_tasks.py decisao gravar --pergunta "Publico o guia novo hoje?" \
  --sobre "O guia de instalação, já revisado." --recomendacao "Publicar hoje." \
  --se-sim "O guia entra no site em uma hora."
```

| Pedido | Serviço |
| --- | --- |
| gravar | `decisao gravar --pergunta --sobre --recomendacao --se-sim [--se-nao --tarefa @n --prazo AAAA-MM-DD --no-lugar <chave>]` |
| retirar | `decisao retirar <chave>` |
| contar, sem texto | `decisao contagem`: gravadas, recusadas e avisos, no total e por dia |

- **Tamanhos:** até 140 caracteres; `--sobre`, até 200. `--se-nao` só quando recusar tem custo.
- **Recusa:** diz tudo o que falta corrigir de uma vez. A pergunta é uma frase, com uma
  interrogação, no fim. "Abaixo" e "acima" só passam em medida, como "abaixo de 2%".
  Código de tarefa vai entre parênteses, depois do nome: `a chave nova (@12)`.
- **Uma por decisão:** duas perguntas são duas gravações. Gravar a mesma pergunta atualiza a anterior.
- **Encerra** com `retirar` ou com `--no-lugar`. Recado de outro agente e aviso automático não mudam nada.
- **Chat continuado com outro id** pelo aplicativo é o mesmo chat.
- **Mensagem da pessoa no chat:** tira da fila todas as gravadas dali e as guarda por 3 dias em
  `talvez_resolvidas`. Se ela não respondeu uma delas, grave a mesma pergunta: volta para a fila.
  Se respondeu, `retirar`.
- **Onde fica:** `local/decisoes-gravadas.json`, só nesta máquina. Só conversas do Claude gravam.
- **Aviso:** se a resposta traz "**Você decide:**" preenchido e nada foi gravado na rodada,
  o hook pede a gravação, uma vez.
- **Tela:** `/api/decisoes` devolve os campos em `campos`; `/api/decisoes/<chave>`, a resposta
  inteira do agente. `talvez_resolvidas` traz também a hora da mensagem, em `mensagem_em`.
