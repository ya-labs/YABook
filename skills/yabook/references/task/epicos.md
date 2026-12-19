# YABook Tasks: contexto de épicos

Para dividir execução entre agentes, siga o padrão de
[delegação a subagentes](../subagentes.md), considerando dependências e
conflitos de edição antes de paralelizar.

Leia ao registrar uma decisão de negócio num épico, ao criar ou revisar o anexo
de contexto e quando `task review` apontar contexto ausente ou antigo.

## Hierarquia e conclusão

- Épico agrupa épicos ou histórias, com até dois níveis de épico e sem ciclos.
  História representa uma entrega e agrupa tarefas. Filho sem `nivel` assume
  história dentro de épico e tarefa dentro de história.
- Uma história sem issue, branch ou demanda vira épico ao receber outra
  história. As tarefas filhas diretas passam a histórias com IDs e vínculos
  preservados. A promoção fica no histórico. Se a mãe já representa uma
  entrega, crie um épico acima. O review aponta hierarquias legadas candidatas.
- `task start <épico>` direciona horas de trabalho geral ao épico sem ativá-lo
  como tarefa nem mover sua coluna. Editar um card preserva a tarefa ativa.
- Conclua épicos pelo quadro ou CLI. Merge registra a integração, preservando
  sua coluna. História com filhas abertas continua aberta no merge. Histórias
  e tarefas com branch ou PR vinculado exigem merge antes da conclusão.
- Com issue e PR, o sistema move o card: branch, Em andamento; PR aberto, Testes;
  merge, Concluído; o que o agente devolve da validação, Ajustes. Não mova à mão.
  Branch e PR feitos fora da conversa entram na conferência do início da conversa
  e do fim do turno, a cada cinco minutos. O movimento da pessoa no quadro fica.
- Chamado (`demanda` no card ou acima dele) e trabalho sem código seguem com o
  agente: branch, PR e merge só entram no histórico do chamado.
- PR na branch padrão sem `Closes` da issue da branch é entrega parcial: fica no
  histórico, e o card e a issue continuam abertos.

## Quando o épico precisa de contexto

Um épico aberto precisa de contexto quando tiver pelo menos duas filhas diretas
não arquivadas (inclusive as concluídas), ou uma decisão de negócio registrada.
Ao registrar a decisão no histórico, use `task edit @N --contexto-epico-decisao`.
Perguntas ficam fora da contagem. Cada épico aninhado conta como uma filha,
e tem seu próprio anexo quando elegível.

## Anexo

Anexe com `task anexar @N caminho.md --nome contexto-<N>.md --local`, usando o
número do card do épico: `contexto-291.md` no @291. Anexos antigos nomeados pelo
código de demanda ou projeto ou pelo ID continuam valendo; renomeie-os com
`task editar-anexo @N <anexo> --nome contexto-<N>.md` na próxima revisão.
Prefira o armazenamento local. Se a pessoa autorizar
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
Ao integrar o PR de uma filha (`gh pr merge`) ou movê-la para Concluído pela CLI,
o YABook avisa para revisar o anexo, ou criá-lo quando o épico for elegível; a
escrita continua com o agente.
Atualize o conteúdo quando a revisão encontrar informação durável nova ou inválida.

## Revisão

`task review` aponta contexto ausente nos épicos elegíveis, ou anexo
`contexto*` com nome fora do padrão, e o início de sessão repete os épicos com
contexto ausente, fora do padrão, sem data ou desatualizado. Se houver uma
descendente em uma coluna de papel `ativo`, sinaliza anexo com mais de sete dias
desde `alterado_em` ou anexo legado sem data. Ajuste o limite em
`tasks.contexto_epico_dias` na configuração da máquina. A data do card e o
horário do arquivo no disco não substituem o metadado. O review consulta os
metadados mesmo quando o arquivo local pertence a outra máquina.

Anexo legado sem metadado de alteração: na próxima revisão substantiva, use
`task editar-anexo` para atualizar o conteúdo e gravar a data, mantendo o nome
pelo ID do épico.
