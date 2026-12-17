# Documento de planejamento no Tasks

O Markdown compartilhado `planejamento-<N>.md` é a fonte do planejamento
da tarefa @N, inclusive ao retomar em outra máquina. A anotação
“Planejamento” indica o nome do anexo, a última mudança e o próximo passo.
A manutenção segue a política do Tasks. A prévia não altera documentos do
projeto nem cria artefatos no GitHub.

1. Leia o card com `task show @N`. Se já houver anexo, baixe a chave atual
   com `task baixar-anexo @N <chave> --output <arquivo-temporário-novo>`
   e leia o Markdown antes de responder, mesmo em rodada sem alteração.
2. Na primeira rodada que exigir persistência, monte o Markdown em UTF-8
   com objetivo, escopo, decisões, hipóteses, achados, pendências e próximo
   passo. Se houver anotação legada com o plano completo, use-a como base.
   Anexe com `task anexar @N <arquivo> --nome planejamento-<N>.md
   --compartilhado --revision <revisão>`. O limite é 1 MB.
3. Nas rodadas seguintes, incorpore apenas fatos e decisões novos, mantendo
   as hipóteses identificadas. Substitua o conteúdo pelo comando
   `task editar-anexo @N <chave> --arquivo <arquivo> --revision <revisão>`.
   Mantenha o nome. A chave pode mudar com o conteúdo, então consulte o
   card novamente antes de atualizar a anotação.
4. Após confirmar a gravação, crie ou edite a anotação “Planejamento”
   com o nome do documento, uma frase de atualização e a próxima ação.
   Preserve o texto legado até confirmar que a migração foi gravada.
   Atualize também o próximo passo do card.

Se a revisão mudar, releia a versão atual e incorpore as alterações antes
de tentar novamente. Se a sincronização estiver atrasada, use a revisão
mais recente após sincronizar o Tasks. Se o anexo apontado estiver
ausente, inacessível ou duplicado, informe a condição e preserve o
conteúdo atual até localizar a cópia correta. Só crie um anexo quando
houver uma primeira gravação ou migração legada inequívoca.
