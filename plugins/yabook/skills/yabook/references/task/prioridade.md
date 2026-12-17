# Prioridade

Campo opcional `prioridade`: de 1 (mais urgente) a 5 (menos urgente). Responde
"por onde começar"; não altera prazo, Size nem a ordem manual do quadro, não é
herdado do épico e não vai para o GitHub Project.

- Definir e limpar: `task edit @n --prioridade 1-5` e `--unset prioridade`.
  No quadro, pela tela da tarefa ou direto no card, no modo Editar.
- Quem decide é a pessoa. Grave prioridade só a pedido dela ou depois que ela
  confirmar a sua proposta; a política `automatic` não dispensa isso.
- Ao propor para várias tarefas, mostre uma tabela com a prioridade e o motivo
  de cada uma. Reserve P1 para poucas: se tudo é urgente, a ordem não ajuda.

## `task fila`

`fila [--limit 5] [--recorte trabalho|pessoal]` lista o que começar, das colunas
com papel `entrada` e `pronto`. Use quando a pessoa perguntar qual é a próxima
tarefa ou o que fazer agora.

- Ordem: prioridade e, em seguida, a última alteração, da mais recente para a mais
  antiga. Sem prioridade fica por último. O quadro repete essa ordem em
  **Ordenar: prioridade**.
- Prazo não entra na ordem: confira `prazo` nos itens antes de sugerir o primeiro.
- Ficam de fora épicos, perguntas, tarefas com `aguardando` e tarefas com
  dependência não concluída.
- `sem_prioridade` conta quantas da fila ainda não foram marcadas. Se forem
  muitas, ofereça uma proposta em vez de tratar a ordem como decidida.

O início de sessão mostra `Urgentes (P1)` com as P1 abertas que não aparecem em
`Prazos`. É aviso: não troque a tarefa ativa por causa dele.
