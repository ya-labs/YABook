# YABook Tasks

Use para `task` e `do task`: tarefas pessoais num repositório de dados privado,
separado da memória. Execute `python3 scripts/yabook_tasks.py <serviço>` relativo
à skill; a máquina se configura na seção `tasks` de `~/.config/yabook/config.json`
(ou `YABOOK_CONFIG`).

## Complementos

Este núcleo basta para consultar e manter tarefas. Leia um complemento só quando
o assunto surgir:

- [contratos](task/contratos.md): ao preencher `descricao` ou `relatorio_conclusao`.
- [captura](task/captura.md): em `task capture`, `task retroativo`, troca da
  tarefa ativa, janelas do hook, sincronização e ações do quadro pendentes.
- [horas](task/horas.md): em `task log`, `task horas mover`, `task sheet` e na Ficha.
- [size](task/size.md): ao estimar ou reestimar Size, em `task estimativa` e
  `task calibrar`.
- [card](task/card.md): ao registrar informação nova confirmada (anotação,
  anexo, link ou memória vinculada) e na edição pelo site.
- [épicos](task/epicos.md): no anexo de contexto de épicos e nos avisos do review.

## Inicialização

- `task init` roda `init-plan --output <arquivo>` e mostra repositório, pasta,
  máquina, operações e avisos, sem alterar nada. Opções: `--repository
  dono/nome`, `--root`, `--machine`, `--confidential <pasta>`, `--terms
  <arquivo>`.
- `do task init` roda `init-apply --plan <arquivo> --approval-hash <hash>` com o
  plano apresentado; plano, conta, remoto ou pasta alterados exigem novo plano.
- Padrão: `YABook-task-<loginGitHub>`, o mesmo nas duas máquinas (a segunda
  conecta o existente); outra conta exige repositório privado existente.
- A aplicação define `core.hooksPath` para `.githooks` e, com `--terms`, grava
  `yabook.terms` no Git local. Sem lista, o `pre-commit` apenas avisa.

## Formato

Cada tarefa é `tarefas/<id>.md` com frontmatter: `id`, `numero` (`@n` na criação,
aceito nos comandos; `numerar [--corrigir]`), `tipo` (`demanda`, `projeto`,
`especificacao`, `issue`, `tarefa`, `pergunta`), `titulo`, `coluna`, `descricao`
(obrigatória ao criar pelo agente), `maquina` (de `tasks.machine` na criação;
cards sem o campo aparecem como `trabalho`) e `size` (1–5 na escala das issues,
obrigatório ao criar: o da issue ou estimado; reestime só com mudança de escopo;
`size_manual` prevalece). `rodada` sobe ao voltar da validação ou do Concluído; com ajustes, vá
à coluna Ajustes.

Quando houver: `relatorio_conclusao`, `ordem`, `projeto`, `demanda`, `issue`
(`dono/repo#n`), `prazo` (`AAAA-MM-DD`), `proximo_passo`, `aguardando` (de quem
ou do quê; a gravação mantém `aguardando_desde`), `sobre`, `destinatario`,
`enviada_em`, `resposta` e `refs` (`confidencial:`, `yabook:` ou `github:`).
`config.yml` guarda rótulos e a ficha; `quadro.yml`, colunas com papel
`entrada`, `pronto`, `ativo`, `validacao`, `concluido` ou `arquivado`.

### Retorno de demanda concluída

Reabra em Em andamento e registre “Retorno após conclusão”. Após análise,
mova para Ajustes se houver falha na entrega ou mudança solicitada. Para espera
externa, mantenha Em andamento e registre `--aguardando`. Em `automatic`, aplique
o [fluxo de retorno](task/retornos.md) sem nova confirmação.

Hierarquia: um épico agrupa épicos ou histórias, com até dois níveis de épico.
Uma história representa uma entrega e agrupa tarefas. Filho sem `nivel` assume
história dentro de épico e tarefa dentro de história. Ao vincular uma história
a outra sem issue, branch ou demanda, a mãe é promovida a épico com registro no
histórico. As tarefas filhas diretas da mãe passam a histórias e conservam
seus IDs e vínculos. Se a mãe já é uma entrega, crie um épico acima. `pessoal` é calculado (sem
demanda ou projeto na cadeia), gravado só quando a pessoa marca; `--unset pessoal`
volta ao cálculo. Iniciativa pessoal exibe só a issue própria como código.
Editar mantém a tarefa ativa. Merge mantém histórias com filhas abertas.

Dependência entre tarefas do quadro: `task edit @n --depende-de @outra`
(repetível), `--remover-dependencia @outra` ou `--unset dependencias`. `task show`
exibe os dois sentidos e `task review` lista trabalho em andamento com
dependências pendentes. Espera externa vai em `aguardando`.

- Grave só pela biblioteca do runtime (recusa revisão diferente da lida).
- Campos versionados usam texto técnico e genérico; cliente, base, ambiente e
  acessos vão ao complemento confidencial, só como `refs`.
- A gravação recusa termos da lista local; não os mova para outro campo.
- `validate` confere configuração, quadro e todas as tarefas.
- `descricao` e `relatorio_conclusao` seguem [contratos](task/contratos.md); os
  modelos também saem em `add --help` e `capture --help`.

## Perguntas pendentes

Registre com `task ask` a resposta necessária para avançar, validar ou encerrar
trabalho, inclusive repasses combinados, e vincule a tarefa em `--sobre`. O
destinatário padrão é Você; para terceiros, use o nome ou a função de quem
responde. A pessoa usuária faz o envio; quando ela confirmar, grave
`task edit <pergunta> --enviada-em <data>`. Envio e resposta são eventos
distintos: mantenha a pergunta aberta até `task answer`.

`task review` agrupa perguntas por destinatário e conta os dias desde o envio ou
a criação; `task review --sobre <tarefa>` inclui ancestrais e descendentes.

### Título e código da demanda

Escreva um título que descreva o trabalho. Informe o número do chamado no
campo `demanda` para que o quadro exiba o rótulo. A regra vale para criação,
captura e alterações de título ou demanda. Exemplo: título “Transferir carteira
de clientes sem compra”, campo `demanda: 123456`. Outros números que descrevem
o trabalho, como versões, podem aparecer no título.

## Comandos

O agente interpreta o texto livre e chama o serviço com campos estruturados.

| Pedido | Serviço |
| --- | --- |
| `task` | `summary`: ativas, tarefa ativa, prazos, perguntas e colunas |
| `task show <id>` | `show`; inclui o complemento confidencial quando existe |
| `task search <termo>` | `search [--tipo] [--coluna] [--projeto] [--nivel] [--pai]`; `--projeto` inclui herdados |
| `task review` | `review`: perguntas abertas, atrasadas, próximas, sem prazo, sem `size`, sem `descricao` e paradas |
| `task add <texto livre>` | `add --tipo --titulo --descricao --size [--nivel --pai --pessoal sim\|nao --demanda --projeto --issue --prazo --coluna --proximo-passo --ref --sobre --body]` |
| `task edit <id> <mudança>` | `edit <id> [campos] [--unset] [--append <registro>] [--revision]` |
| `task anotacao`, `anexar`, `editar-anexo`, `baixar-anexo`, `memorias` | sintaxe em [card](task/card.md) |
| `task forget <id>` | `forget <id> [--motivo]`: arquiva sem apagar |
| `task start <id>` | `start`: define a tarefa ativa e leva `entrada`/`pronto` ao papel `ativo`; `start --sem-tarefa` segue a sessão sem tarefa |
| `task ask <pergunta>` | `ask [--sobre <id>] [--destinatario <nome>] [--enviada-em <data>]` |
| `task answer <id> <resposta>` | `answer <id> <resposta> [--proximo-passo <ação>]` |
| `task capture [assunto]` | `capture --input <lote.json> [--apply] [--approval-hash]`; lote em [captura](task/captura.md) |
| `task retroativo` | `retroativo --sessao <id-do-aviso>` mostra as janelas; após `do task retroativo`, `--apply --approval-hash <hash-da-previa>` |
| `task log <id> <horas> [obs]` | `log [--data]`: duração manual sem horário; com horário, `--inicio HH:MM --fim HH:MM [--observacao]` calcula a duração do intervalo |
| `task horas mover` | `horas mover --data --de --para [--janelas]`: janelas do dia para outra tarefa |
| `task board` | `board --serve [--port]`: site em `127.0.0.1` (porta `tasks.port` ou 8765), com modo Editar; `--output <arquivo>`: cópia estática |
| `task issue` | `issue --fase inicio\|revisao\|integrado [--ref] [--registro] [--pr]`: tarefa da issue; o hook aplica na branch (copiando o `Size` por `--size-da-issue`), no PR e no merge |
| `task issue --criar --ref dono/repo#n` | cria no Backlog sem ativar; se já existe, só completa Size e parentesco disponíveis |
| `task espelhar` | `espelhar [--simular]`: Status/Size no Project da issue, só avança (`tasks.espelho.status`) |
| `task estimativa` | `estimativa`: horas das concluídas por `size`, com as fora da faixa |
| `task sync` | `sync`: commit local, pull com rebase e push; conflito aborta sem descartar |
| `task clean` | `clean [--days] [--apply]`: concluídas antigas e duplicatas |
| `task sheet [dia\|semana]` | `sheet [--data] [--semana]`: sugestão diária ou semanal |
| `task events` / `task analyze` | `events [--pending] [--limit]`; `analyze --id <evento> --resultado <texto>` |
| `do task policy automatic\|manual` | `policy <modo>` |

- Antes de trabalhar, rode `task start` na tarefa do chamado ou da issue;
  `task start <épico>` direciona o trabalho geral ao épico, sem ativá-lo ou mover sua coluna. Troca e janelas seguem [captura](task/captura.md).
- Ao registrar decisão ou entrega, releia **Próximo passo**. Se o registro
  resolver a ação pendente, grave a próxima ação confirmada junto
  (`edit --append ... --proximo-passo ...` ou `answer --proximo-passo ...`).
  Preserve perguntas abertas e ações válidas; sem mudança, mantenha o campo.
  Releia a tarefa após gravar.
- `--prazo`: `AAAA-MM-DD`, `DD/MM[/AAAA]`, `hoje`, `amanhã`, `+Nd` ou dia da
  semana. Prazo citado na conversa vai para a tarefa.
- `automatic`: grave direto e informe; nunca peça `do` ou confirmação para manter
  tarefas. Só `manual` aplica após `do task`. Consulta nunca exige `do`.
- `clean` sem `--apply` só lista; duplicatas nunca são removidas sozinhas.
- Conclua épicos pelo quadro ou CLI. O merge registra a integração e mantém a
  coluna do épico. Histórias e tarefas com branch ou PR vinculado exigem merge
  antes da conclusão. Histórias com filhas abertas permanecem abertas no merge.
