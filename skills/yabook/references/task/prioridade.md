# Prioridade

Campo opcional `prioridade`: de 1 (mais urgente) a 5 (menos urgente). Responde
"por onde começar"; não altera prazo, Size nem a ordem manual do quadro e não
vai para o GitHub Project.

O sistema calcula na leitura, sem regravar cards: vale a do próprio card; sem ela,
defeito (`tipo_trabalho: correcao`) é P2, ou P1 em épico P1, e o resto herda do
ancestral mais próximo. Chamado só usa a do próprio card. Sem encaixe, fim da fila.

- Definir e limpar: `task edit @n --prioridade 1-5` e `--unset prioridade`.
  No quadro, pela tela da tarefa ou direto no card, no modo Editar.
- Sugira só a prioridade dos épicos em `epicos_sem_prioridade`, com o motivo; a
  pessoa confirma antes de gravar. Reserve P1 para poucos.

## `task fila`

`fila [--limit 3] [--recorte trabalho|pessoal]` lista o que começar, das colunas
com papel `entrada` e `pronto`. Use quando a pessoa perguntar qual é a próxima
tarefa ou o que fazer agora.

- Ordem: prioridade e, em seguida, a última alteração, da mais recente para a mais
  antiga. Sem prioridade fica por último. O quadro repete essa ordem em
  **Ordenar: prioridade**.
- Prazo não entra na ordem: confira `prazo` nos itens antes de sugerir o primeiro.
- Ficam de fora épicos, perguntas, tarefas com `aguardando` e tarefas com
  dependência não concluída.
- `prioridade_motivo` diz de onde veio a prioridade; `sem_prioridade` conta as sem encaixe.

Quando a tarefa da conversa termina, o hook entrega as três primeiras uma vez. Com
trabalho em andamento, nem a fila nem `Urgentes (P1)` entram no contexto. O evento
`mover` do início guarda `escolha` (`prioridade`, `pedido` ou `outra`) e `posicao`;
`plan retro` lista as entregas por origem.
