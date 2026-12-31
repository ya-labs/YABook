# Frentes e plano

Frente é uma área de trabalho contínua, como `+Tasks`, com um agente dono e um
plano: os cards em ordem. O plano fica em `frentes/<frente>.json`, na base de
tarefas. A etapa nunca é copiada; vem de cada card.

| Pedido | Serviço |
| --- | --- |
| "continue a +Tasks" | `frente continuar +Tasks`: assume o número da frente neste chat e devolve o necessário |
| Ver o plano | `frente mostrar +Tasks`, sem assumir |
| Criar ou mudar | `frente definir +Tasks [--agente '$n'] [--assunto <nome>] [--documento <página>] [--cuida "<assuntos>"]`; sem `cuida`, a saída avisa |
| Quem cuida de um assunto | `frente quem <assunto>`: uma linha com a frente, o coordenador e como mandar mensagem; sem um claro, os mais prováveis |
| Ver o que cada chat recebe | `frente fichas`: em Markdown, a ficha de cada dono de frente e do Orquestrador, os tokens e o que falta |
| Dar dona aos cards antigos | `frente donas` conta quantos ficam com cada frente e por qual regra; só `--apply` grava |
| Escolher a cor | `frente definir +Tasks --cor <nome>`: `azul`, `verde` (verde-água), `laranja` (rosa), `roxo`, `marrom` (roxo acinzentado), `amarelo` (azul-claro), `vermelho`, `preto` (cinza), `branco` (lilás-claro) ou o mesmo com `-quadrado` (cor igual na tela, para quando as cores acabarem); duas frentes não usam a mesma |
| Escolher o emoji | `frente definir +Tasks --emoji 📋`: a marca antes do número no nome do chat do dono; duas frentes não usam o mesmo, a bússola é do Orquestrador, e `-` apaga |
| "Fechado": escrever o plano no Docs | `frente escrever +Tasks [--desde "21/12 21:53"]`, em segundo plano (leva minutos); confira as páginas e `avisos` e crie os cards que faltam. Sem a fala que fecha, sai como rascunho, que o `definir` recusa |
| Conferir o Docs | `yabook_docs.py conferir [--corrigir]`: links, índice e repetidos; `ligar` corrige a cada commit |
| Gravar o plano fechado | `frente definir +Tasks --plano <arquivo.json>`; substitui os cards do anterior e leva os prontos para a coluna Pronto; `ficaram_no_backlog` traz o motivo dos outros |
| Pôr ou mover um card | `frente incluir +Tasks @n --posicao <número\|agora\|seguida\|fim>` |
| Tirar um card | `frente retirar +Tasks @n`; ele volta ao Backlog |
| Cards do assunto fora do plano | `frente sem-plano +Tasks` |
| Criar já com o plano | `add` ou `issue criar` com `--plano 2` ou `--plano depois:1.1` |
| Deixar um card para depois | `frente depois +Tasks @n [--texto 1.1]`; sai do plano, sem mudar de etapa |
| Cards da frente que falta decidir | `frente decidir +Tasks` |
| Renomear | `frente renomear +Antigo +Novo`; com `--previa`, mostra o que muda sem gravar |
| Listar ou excluir | `frente list`; `frente excluir +Tasks`, que mantém os cards |

Renomear mantém agente, cor, assunto, cards, planos, pausas e histórico; só o rótulo dos
planos passa a usar o nome novo (`Novo-2`). O nome antigo continua achando a frente nos
comandos, nas rotinas e em `docs/frentes.json`. O arquivo `frentes/<frente>.json` não muda
de nome: ele é a chave fixa, e a troca grava só `nome` e `nomes_antigos`. Nome de outra
frente, atual ou antigo, é recusado. **Atualize todos os PCs antes de renomear**: numa versão anterior a frente renomeada não
abre, e o chat dela fica sem os avisos do Tasks. Com o nome antigo, `definir` diz qual frente
alterou e recusa plano.

Todo card novo guarda em `frente_dona` o id fixo da frente do chat que o criou: a que ele
coordena ou desenvolve ou, sem ela, a da equipe. O ajudante conta como o chat que o abriu;
chat sem frente cria card sem dona. O card num plano é da frente do plano.

Quem coordena decide cada card da frente: entra num plano ou fica para depois, com a
versão em `fora_do_plano`. Sem escolha, a criação avisa e o painel Agentes conta em
"Falta decidir", menos o que ainda está no Backlog. Frente sem card em plano não é cobrada.

Formato do arquivo: `{"frente": "+Tasks", "agente": "$58", "assunto": "tasks",
"documentos": ["tasks/README.md"], "cards": [{"card": 679}]}`.

O modelo do `escrever` é `{"plano": {"modelo": "<nome>"}}` na configuração do YABook;
sem ele, vale o padrão do programa Codex. `plano.docs` informa a pasta do Docs.

## Continuar em outro chat

1. Rode `frente continuar` e leia as páginas de `documentos` no Docs.
2. Siga `atual`: etapa, branch, PR e o que falta. `proximo` é o card seguinte.
3. Diga à pessoa cada item de `avisos` antes de editar: outro chat com o mesmo
   número ou código que ficou em outro computador.

Card que entra depois do plano fechado fica marcado. A posição é decisão da
pessoa; sem resposta, use `fim`.

O quadro mostra o plano ao lado dos filtros: o nome filtra, a seta abre a lista.
"Espera seu ok" vem de pergunta aberta para a pessoa, de `aguardando` dela ou da
primeira coluna de validação. O início, o PR e o merge chegam ao card pelo fluxo
da issue. Ao fim de cada resposta, o hook anota se o card do plano tem código
que ainda não saiu do computador.

## Ficha do papel

Na abertura e depois de cada compactação, o hook entrega ao chat só a ficha do
papel dele: Orquestrador (bússola no começo do nome do chat), Coordenador (dono
da frente, mesmo sem desenvolvedor) ou Desenvolvedor (o segundo papel da frente
ou quem trabalha num card dela). Sem papel, sai uma linha pedindo `assuma +X`
ou `frente continuar +X`. A ficha não dá permissão.

A mensagem que começa por `YABook assume <cargo>` (também `assuma`, com `$yabook`,
`/yabook` ou `/yabook:yabook`) muda o cargo do próprio chat e já traz a ficha:
`desenhista de telas`, `desenvolvedor` (os dois também com `do +X`) ou `coordenador
do +X`, que pode ser só `+X`, de uma frente que já existe e ainda sem coordenador. O nome da frente pode ter espaço (`+Fluxo Git`), hífen no lugar
do espaço ou o nome antigo; duas frentes diferentes no pedido são recusadas. O mesmo
cargo de novo não muda o cadastro, só apaga a ficha pendente. O coordenador muda o de
outro chat com `agente cargo '$n' desenhista`; ele recebe a ficha na próxima
mensagem. O número, as tarefas e a frente não mudam; o cargo fica em `equipe`
no cadastro, cada troca em `historico_equipe`; dono de frente e Orquestrador são recusados.

O arquivo opcional `papeis.md`, ao lado do config do YABook, acrescenta linhas
que começam com `-` sob um título `## Coordenador`, `## +Frente`,
`## Desenvolvedor +Frente` ou `## $n`.

## Card no pedido ao ajudante

Pedido de desenvolvimento a um ajudante (ferramenta Agent) leva o card em uma linha
só dela: `Card: @123` ou, com vários, `Cards: @123, @124`. Dentro de código a linha não
conta, e duas linhas com cards diferentes não movem nenhum. Sem a linha, com card que
não existe ou já fechado, quem pediu recebe um aviso; mandar a linha ao ajudante por
`SendMessage` corrige.

O card vai para o papel ativo quando o ajudante começa, para validação com o PR aberto
e para concluído com o PR juntado. Parar sem entregar não muda o card: ele pode estar
esperando um teste. `interrompido` aparece só quando o ajudante foi encerrado, pelo
`TaskStop` ou com a conversa que o abriu. Revisor, pesquisador e crítico nunca movem o
card; a linha `tipo_tarefa: ler`, `revisar` ou `decidir` no começo do pedido, antes ou depois
da linha do card, faz o mesmo com o ajudante genérico.

A issue criada pelo ajudante vai para o card do pedido quando o texto dela cita o card
(`@123`). Sem a citação, ela fica sem card e sai um aviso.

## Vários planos

Uma frente pode ter mais de um plano, identificado pelo nome sem `+` e o número
(`Agentes-2`). O plano 1 é a lista de cards da própria frente: a fila, `continuar`
e `mostrar` seguem só ele. Uma tarefa fica em um plano só.

| Pedido | Serviço |
| --- | --- |
| Ver os planos | `frente planos +Agentes` |
| Criar | `frente plano-criar +Agentes --titulo "..." [--descricao "..."] [--documento <página>]` |
| Renomear ou pausar | `frente plano-mudar +Agentes --numero 2 [--titulo "..."] [--situacao planejando\|pausado\|-]`; o plano 1 também ganha título assim |
| Ligar uma tarefa | `frente incluir +Agentes @n --numero 2`; se ela já está em outro plano, só com `--mover` |
| Tirar uma tarefa | `frente retirar +Agentes @n --numero 2`; a tarefa não muda |
| Descartar | `frente plano-descartar +Agentes --numero 2`; o arquivo fica e o número não volta. O plano 1 não é descartado |

Cada plano é um arquivo em `frentes/planos/`. Dois PCs que criam plano sem se falar
repetem o número; a sincronização deixa o mais antigo e renumera o outro.
`frente excluir` descarta os planos 2 em diante e apaga o título do plano 1. A resposta diz o que saiu; `frente restaurar +Tasks` traz a frente e os planos de volta.

## Fila com troca de conversa

Desligada por padrão. `fila.py ligar +Vendas` liga a fila e a troca de conversa nos
chats da frente; `fila.py desligar` desliga tudo. Ligada, o desenvolvedor entrega com
um comando, a conversa se limpa e a próxima tarefa do plano chega; o coordenador só é
acordado por dúvida, conflito, tela para aprovar e resumo. Vale o campo gravado,
nunca uma palavra do texto. Os comandos chegam na ficha de cada cargo.

Ninguém lê o chat do desenvolvedor: com card da fila, a ferramenta de pergunta é
recusada ali, com o comando da dúvida pronto, e a resposta que termina em pergunta
escrita vai ao coordenador na hora. Nada disso vale quando a pessoa escreveu naquele
chat. Um chat abre no máximo 6 turnos automáticos por hora sem mensagem dela nem
tarefa nova.

A troca de conversa também anda sozinha, sem fila nem frente: `troca.py ligar` no
chat liga só a dele, e `fila.py desligar` desliga tudo.

`YABook assume coordenador do +Vendas` num chat novo tira a frente do coordenador
anterior e traz o estado dela, sem acordar o chat antigo. Com a fila desligada, a
frente que já tem coordenador é recusada como sempre.

| Pedido | Serviço |
| --- | --- |
| Limpar os chats dos desenvolvedores | `fila.py limpar +Vendas`; mostra quem limpou e por que os outros não |
| Quem foi acordado, quando e por quê | `fila.py avisos +Vendas` |
| Dar tarefa a quem está livre | `fila.py distribuir +Vendas` |
| Tirar o card de um chat que sumiu | `fila.py soltar @n` |
| Andamento sem acordar ninguém | `fila.py evento comecou\|pr_aberto\|testes_ok\|juntado --card @n` |

`juntado` conclui o card quando o Git daqui mostra a entrega na base; com `merge`
esmagado, informe `--commit <sha> --base <branch>`.

## Dois papéis

Desligado por padrão. `frente definir +Tasks --desenvolvedor novo` liga: o agente
dono vira o coordenador e o desenvolvedor ganha um `$n` com a cor dele (`--cor` troca). `--desenvolvedor -` desliga.

| Pedido | Serviço |
| --- | --- |
| Assumir um papel | `frente continuar +Tasks --papel coordenador\|desenvolvedor`; o desenvolvedor recebe só a task atual e o resumo |
| Ver a fila e por que uma task foi pulada | `frente fila +Tasks` |
| Pausar ou liberar a fila | `frente pausar +Tasks`; `frente retomar +Tasks` |
| Devolver um card | `frente devolver +Tasks @n --estado conferir\|bloqueada\|plano --texto "..."` |
| Caixa de entrada | `frente caixa +Tasks` |
| Subetapas | `subetapa @n incluir --titulo "..." [--teste "<comando>" --arquivo <caminho>]`; `subetapa @n marcar --numero 1 --estado feita` |
| Entrega num commit só | `entrega @n definir --teste "<comando>" --arquivo <caminho>`; `entrega @n fechar` |
| Conferir sem devolver | `entrega @n conferir` |

Com teste indicado, `marcar --estado feita` e `entrega fechar` testam e fazem o commit
só dos arquivos indicados. Sem teste em nenhuma subetapa, o commit é um só, com o teste
da task; `devolver --estado conferir` o faz se faltar e confere antes da caixa.
Fora da raiz do repositório, use `--repo-dir`.

### Desenvolvedor sozinho

`frente rodar +Tasks [--continuo]` olha a fila sem modelo e abre uma sessão nova por
task, numa worktree dela. Desligado até a configuração desta máquina ter o horário e a frente:

```json
{"tasks": {"desenvolvedor": {"horario": "22:00-06:30", "abre_ate": 70, "suspende_em": 75,
  "frentes": {"+Tasks": {"repositorio": "C:/repo", "base": "dev"}}, "entregar": false}}}
```

- `frente pausar` deixa a task atual terminar e não abre outra.
- Em `suspende_em`, tudo para e o card guarda onde parou; só `frente retomar`, em cada
  frente, continua a mesma conversa. Fora do horário também para, mas volta sozinho.
- `entregar` abre o PR e faz o merge na base, com a conferência feita e os testes do
  GitHub verdes. PR sem teste nenhum não entra.
- O que aconteceu fica em `local/desenvolvedor/<frente>.log`, na base de tarefas.

O item sai da caixa quando o card muda: `conferir` ao deixar a primeira validação,
`bloqueada` com `task answer` e `plano` com `task edit @n --unset aguardando`.
