# YABook Tasks: contexto de épicos

Leia ao registrar uma decisão de negócio num épico, ao criar ou revisar o anexo
de contexto e quando `task review` apontar contexto ausente ou antigo.

## Quando o épico precisa de contexto

Um épico aberto precisa de contexto quando tiver pelo menos duas filhas diretas
não arquivadas (inclusive as concluídas), ou uma decisão de negócio registrada.
Ao registrar a decisão no histórico, use `task edit @N --contexto-epico-decisao`.
Perguntas ficam fora da contagem. Cada épico aninhado conta como uma filha,
e tem seu próprio anexo quando elegível.

## Anexo

Anexe com `task anexar @N caminho.md --nome contexto-<código-ou-slug>.md --local`.
Use o código próprio ou o ID do épico, por exemplo `contexto-1234.md` ou
`contexto-projeto-1234.md`. Prefira o armazenamento local. Se a pessoa autorizar
compartilhar, revise o conteúdo e mantenha informações confidenciais na base local.

Modelo em Markdown:

- **Objetivo e escopo** — propósito, limites e resultados esperados.
- **Modelo de dados ou peças envolvidas** — entidades, relações e componentes estruturais.
- **Regras de negócio** — regra confirmada, origem e data. Exemplo: “Aplicar a validação na confirmação do pedido. Origem: decisão da análise em AAAA-MM-DD.”
- **Padrões adotados** — convenções duráveis e decisões técnicas.
- **Ferramentas e armadilhas** — formas confiáveis de investigar e problemas recorrentes.
- **Pontos de atenção** — limites e invariantes importantes para futuras alterações.

Mantenha andamento, pendências, inventário de arquivos e perguntas e respostas
brutas nos registros próprios. Se uma regra reutilizável e sem dados confidenciais
já foi registrada via `learn`, escreva seu ID e vincule pelo comando `task memorias`
quando aplicável. Revise o anexo ao receber uma resposta da análise ou decisão da
pessoa, descobrir regra, ferramenta ou armadilha relevante, e concluir uma filha.
Atualize o conteúdo quando a revisão encontrar informação durável nova ou inválida.

## Revisão

`task review` aponta contexto ausente nos épicos elegíveis. Se houver uma
descendente em uma coluna de papel `ativo`, sinaliza anexo com mais de sete dias
desde `alterado_em` ou anexo legado sem data. Ajuste o limite em
`tasks.contexto_epico_dias` na configuração da máquina. A data do card e o
horário do arquivo no disco não substituem o metadado. O review consulta os
metadados mesmo quando o arquivo local pertence a outra máquina.

Anexo legado sem metadado de alteração: na próxima revisão substantiva, use
`task editar-anexo` para atualizar o conteúdo e gravar a data, mantendo o nome
pelo ID do épico.
