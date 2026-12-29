# YABook Tasks: card, anotações e anexos

Leia ao registrar informação nova e confirmada numa tarefa (anotação, anexo,
link ou memória vinculada) e ao orientar a edição pelo site.

## Comandos

| Pedido | Serviço |
| --- | --- |
| `task anotacao <id> <ação>` | `anotacao <id> <ação> [--numero N] [--titulo ... --texto ...] [--revision ...]` |
| `task anexar <id> <arquivo>` | `anexar <id> <arquivo> --local\|--compartilhado [--nome ...] [--revision ...]` |
| `task editar-anexo <id> <chave>` | `editar-anexo <id> <chave> --revision ... --nome ...\|--arquivo ...\|--excluir` |
| `task documento-geral <id> <chave\|doc-…>` | `documento-geral <id> <chave> [--classificacao interna\|confidencial\|restrita] [--resumo ...\|--arquivo ...] [--omitido ...] [--vincular <chave>\|--excluir] [--apply --approval-hash ...]` |
| `task baixar-anexo <id> <chave>` | `baixar-anexo <id> <chave> --output <arquivo-novo>` |
| Ligar card e página do Docs | `documento ligar @n <pagina.md[#secao]>`, `desligar` ou `ver <@n\|pagina.md>`; `yabook_docs.py conferir --corrigir` completa o lado que falta |
| Passar anexos para o Docs | `documento transferir [@n ...] [--assunto <pasta>] [--confidenciais] [--conferi <chave>]`; após o push do Docs, `documento retirar [@n ...]`. Os dois mostram a lista à pessoa antes de `--apply --approval-hash` |
| `task memorias` | `memorias tarefas ID_DA_MEMORIA`, `memorias vincular @N --memoria ID --revision REVISAO` e `memorias desvincular` com os mesmos argumentos |

No site, `task forget` equivale a Arquivar no card em modo Editar: informe o
motivo e salve o rascunho.

## Informações da tarefa

- A máquina de origem aparece em **Campos** ao abrir o card. O filtro **Máquina** no Quadro vale para as
  apresentações Quadro e Lista e pode ser combinado com os demais filtros.

- Use **Editar** no cabeçalho do card aberto para ativar o rascunho. **Sair** ou **Descartar** no mesmo lugar volta à leitura do card.
- Anotações têm número por tarefa, título e texto. O site aplica criar, editar e excluir no rascunho e grava em Salvar. Número excluído não é reutilizado.
- Ao receber informação nova e confirmada, abra a tarefa por `task show` e use a revisão lida. Se enriquecer uma nota do mesmo assunto, edite-a por número preservando o conteúdo válido. Se for assunto novo, crie uma nota. Exclua apenas a pedido da pessoa.
- Quando mudar o escopo, atualize a descrição e registre a mudança e a origem em `edit --append`. Atualize o próximo passo se a decisão afetar a execução. Se o inventário estiver pendente, aguarde a fonte confirmada.
- Anexe o arquivo real quando recebido ou localizado e relevante. Use `--local` para material interno ou confidencial e um nome genérico no card. Use `--compartilhado` para arquivo aprovado para o repositório privado de tarefas. A cópia estática não inclui anexos. Cada arquivo tem até 1 MB.
- Abaixo de **Relacionamentos** no painel da tarefa ficam **Documentos**, **Links** e **Anotações**. Em Documentos, **Adicionar arquivo** guarda na pasta do assunto no Docs, faz o commit e o push; os anexos antigos seguem na mesma lista. Use **Editar → Links → Adicionar link** para incluir endereços HTTP ou HTTPS. O nome é opcional e pode ser adicionado ou alterado em **Editar nome**. As mudanças entram no rascunho e são gravadas ao usar **Salvar** no quadro. Os links ficam no repositório privado de tarefas e aparecem no painel ao vivo.
- Na política automática, use esses comandos quando a tarefa e a evidência forem claras. Se houver conflito com decisão anterior ou dúvida sobre o destino/sigilo, resolva antes de gravar.

A tela **Materiais** do site reúne anexos, links e anotações de todos os cards, com busca e filtros por
máquina e confidencialidade. É só consulta: para alterar, abra o card pela linha. Os textos livres continuam na tela **Anotações**.

A tela **Documentos** lê as páginas do Docs desta máquina por frente, planos e estudos, com busca por título, resumo, assunto, frente, tipo e texto, o que mudou
nos últimos sete dias, os pontos em aberto dos planos e os fixados. `docs/indice-da-tela.json`, opcional no Docs, escolhe grupo, resumo, título, tipo, situação, nota e o que vale no lugar (`substituido_por`) de cada página. É só leitura: para alterar uma página, a pessoa pede ao agente.

## Issue sem card

No início da conversa, em segundo plano, o YABook cria no Backlog, com Size e pai, o card que falta para
issue aberta há mais de 1 hora, criada pela pessoa ou atribuída a ela, no Project de
`.yabook/issue-project.json`. Repositório sem esse arquivo fica de fora. Para o card não voltar, arquive-o
com `task forget`; arquivo apagado é recriado.

## Documento geral do anexo confidencial

O anexo `--local` existe só na base confidencial de uma máquina. O documento geral é a cópia dele com
tarjas no que é crítico: fica no card, vai para o repositório privado de tarefas e permite trabalhar nas
outras máquinas.

1. Ao anexar com `--local`, ou ao achar um anexo local sem documento, copie o texto para um arquivo
   temporário e troque só o que é crítico por tarja com o tipo: `[cliente]`, `[pessoa]`, `[contato]`,
   `[valor]`, `[senha]`, `[caminho]`. Mantenha regra, processo, tabela, prazo e decisão. Liste os tipos
   tarjados em `--omitido`. O nome do anexo também é compartilhado.
2. Rode `documento-geral --arquivo` sem `--apply` e mostre à pessoa o texto ou, se for longo, as tarjas e
   onde revisar. Com a confirmação dela, repita com `--apply --approval-hash`. Sem opções de edição, o
   comando lê o documento completo; `task show` e `task retomar` trazem só o começo.
3. O comando recusa termo proibido, caminho local, e-mail, CPF, CNPJ e senha preenchida. Nome, valor e
   condição comercial dependem da revisão: o que for gravado fica no histórico do Git.

O documento acompanha o anexo renomeado ou alterado e sai com a exclusão dele. Se uma máquina com
plugin antigo trocar o anexo, o documento continua legível, sem anexo; religue com `--vincular <chave>`.
No site, use **Editar** no card e confira o texto no rascunho antes de salvar.

## Memórias relacionadas

No card aberto no quadro, use **Vincular memória** para selecionar um registro
da base local. A edição do vínculo é salva na hora e usa a revisão do card.
O mapa mostra **Tarefas de origem** em cada memória vinculada. Na extensão,
abra a memória pela **Tarefa ativa** e volte ao card pelo painel de leitura.

O vínculo feito no quadro ou por `memorias vincular` leva a tarefa à pista da
memória: o agente recebe `@n`, o título, as páginas do Docs citadas no card
(`YABook-docs-…/assunto/pagina.md#secao`) e os nomes dos anexos. O vínculo que o
hook faz pelo uso não entra na pista; no quadro, **Levar à pista** o promove.

O vínculo persiste só no card, pelo ID canônico da memória própria. Uma memória
ausente na máquina aparece como indisponível no quadro e pode ser desvinculada.
Para automação, use os comandos `memorias` da tabela acima.
