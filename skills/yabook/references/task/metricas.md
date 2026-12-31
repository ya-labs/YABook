# Métricas do YABook Tasks

`task metricas [--dias N] [--maquina M] [--atualizar]` lista os resumos diários
de `metricas/AAAA-MM-<máquina>.jsonl`, de todas as máquinas ou de uma.
`--atualizar` recalcula antes os dias recentes desta máquina.

Ao fim de cada turno, no mesmo commit do Tasks, o hook atualiza o resumo de
hoje e dos 7 dias anteriores com atividade, no máximo a cada 10 minutos. Cada
máquina grava só o próprio arquivo, então o sync não gera conflito e qualquer
máquina lê as métricas das outras.

Cada linha traz só contagens de um dia, nunca texto de prompt, resposta ou
memória:

- `hook`: eventos, erros, latência p50/p95 de cada hook (bloqueios por regra e
  `liberados` só aparecem em dias antigos: o hook não bloqueia); comandos `$yabook` usados (modificador, comando e subcomando,
  nunca os argumentos; pedido livre conta como `texto livre`); `atritos` por
  tipo: correção da pessoa, explicação não entendida, pergunta repetida, comando
  refeito igual em seguida e comando
  da rodada de outro agente repetido até 3 turnos depois da troca; `acoes_tasks`:
  anexos, anotações, links, vínculos de memória e reestimativas feitos pelo
  agente, por origem (`pedida` quando a mensagem do turno pediu, senão
  `espontanea`); `issue_size_sync`: tentativas de copiar o Size do GitHub Project
  para o card, por caminho de criação (`hook_issue_create`, `branch` ou
  `cli_issue_create`) e desfecho (`pendente`, `sincronizado`, `falhou` ou `erro`).
  O evento `Estado` é o `yabook_estado.py`: uso, tempo e falha. Pergunta: em duas
  semanas, o agente deixou de abrir os arquivos da fila à mão? Se não, retire o
  comando; se falha ou passa de 2 s, corrija antes de ampliar.
- `contexto`: tokens estimados do contexto injetado, por componente, e sessões.
- `memoria`: prompts, registros injetados e usados, com o uso por sinal
  (`uso_citado` na resposta, `uso_consulta` pelo id na CLI da memória e
  `uso_acao` com dois nomes técnicos do conteúdo nos comandos, caminhos ou
  trechos editados do turno), e `aprendizado` criado nesta máquina (aplicado por
  agente, gatilho e modo automático ou pedido, descartado e pendente).
  `qualidade` acompanha os registros criados 14 dias antes: quantos foram
  injetados, usados, corrigidos ou removidos desde então. `propostas_antigas`
  conta, só no resumo de hoje, as propostas pendentes há mais de 7 dias.
- `tarefas`: eventos, minutos e rodadas do Tasks, e `epicos_contexto`: épicos
  elegíveis por estado do contexto (em dia, ausente, fora do padrão, sem data,
  desatualizado), só no resumo de hoje. `lembretes`: criados por origem
  (agente ou pedido), exibidos no destino, concluídos, mediana de horas até a
  conclusão e concluídos em até 2 dias da primeira exibição; em `agente`, os
  `agente:$n` entregues no chat, mediana de horas até a entrega e os sem entrega
  há mais de 7 dias. O painel conta as aberturas
  da ficha do agente (`agente_ficha`). `visao_agentes`:
  aberturas da visão Agentes por recorte (`agente_lista`). O painel também conta
  o uso da tela Conversas: aberturas, respostas lidas e usos do botão Abrir
  (`conversas_tela`, `conversas_lida`, `conversas_abrir`), sem texto nem id.
- `tokens`: tokens reais dos turnos, lidos dos transcripts do Claude e do Codex
  (entrada, cache lido e escrito, saída e requisições), no total, por tarefa e
  por agente, com `contexto_injetado_pct`, o peso do contexto injetado sobre a
  entrada, e `resposta`: mediana e p90 de caracteres da resposta final. Cada
  turno fica em `tokens/AAAA-MM-<máquina>.jsonl`, com as contagens e o `modelo`
  que gerou mais saída; `modelos` traz a contagem de cada um quando houve mais
  de um. Modelo não informado pelo host fica ausente. Subagentes não entram
  nesses totais. `com_modelo`: turnos com o modelo registrado. O turno também
  leva o `agente_id` (`$n`) da conversa, e a rodada guarda o modelo e os
  `tokens` do seu turno, vazios quando o turno não trouxe uso. As fichas da
  tarefa e do agente mostram o uso por modelo (turnos, entrada, cache e saída),
  somado desses registros de todas as máquinas, e quantos turnos ficaram sem dado.
  O gasto do chat fora dos turnos da pessoa (resposta a aviso automático, pedido
  interrompido sem fim de resposta) fica à parte, em
  `tokens/AAAA-MM-<máquina>-automatico.jsonl`, com `automatico: true`, `tarefa`
  vazia, `card_do_chat`, o card ativo, só informação, e `trecho`, os bytes da
  gravação que a linha conta. Não entra nestes totais,
  nas fichas, nas horas nem na contagem de pedidos. Somado aos turnos, dá o total
  da gravação desde o primeiro fim de resposta visto pelo hook.
- `custo_ms`: custo do próprio cálculo.

Cada subagente do Claude grava uma linha por turno em
`participacoes/AAAA-MM-<máquina>.jsonl` quando termina: card, cargo, tipo de
agente, modelo, começo, fim, tokens do turno e `como_terminou`. A soma dos turnos
é o total do ajudante; cada fim relê todos os turnos e vale a leitura com mais
`respostas` e, no empate, a mais recente (`lido`). O cargo sai da tabela fechada de `participations.py`; tipo genérico fica
`sem cargo`. Fork leva `fork: true` e fica sem tokens. `acao` (ler, programar, revisar, provar, decidir,
planejar, criticar, escrever ou `não sei`) é gravada na abertura e não muda: sai do cargo ou da linha
`tipo_tarefa: revisar` sozinha no começo do pedido, e `regra` é a versão. Linha sem `regra` é da antiga, que errava o tipo.

O card (`tarefa`) só entra com prova, e `origem_card` diz qual: `pr_criado` (PR que
ele abriu no turno), `titulo` (só no primeiro turno), `pedido` (primeiros 300
caracteres) ou `turno_anterior` (retomado sem citar outro card). Dois cards no
mesmo passo dão `ambiguo`; sem sinal, `nenhum`. O gasto do card não soma
`turno_anterior`, que erra mais; ele só entra quando pedido. `card_do_chat` é o
card ativo de quem abriu, só informação. Linha antiga, sem `origem_card`, não
entra no gasto do card. `pr_visto_em` guarda, na ordem de `pr`, a hora em que cada
PR apareceu para o ajudante: quem usa `pr_criado` confere com a hora de criação no
GitHub, porque o endereço pode ser de outro PR. `commit_revisado` guarda o SHA do pedido de revisão quando ele é um só;
`motivo` e `prova_do_motivo` ainda ficam vazios.

No turno de revisor, o fim lê a última linha do relatório,
`VEREDITO: passou | PR 1278 | commit <40 hexadecimais> | barram 0` (ou `barrou`, com
`barram` a partir de 1), e grava `resultado`, `barram`, `pr_revisado`, `commit_revisado`
e `origem_resultado: hook`. Linha citada, em bloco de código, com marcação, incoerente,
de outro PR ou commit, ou duas diferentes no turno: `resultado` fica vazio. Turno que
revisa dois PRs também. Vale o fim do turno: mensagem, entrega ou trabalho depois da linha,
sem repeti-la, a anula; o encerramento que segue a entrega ao chat pai, não, nem traz a linha que faltou nela. Turno retomado
sem repositório no pedido usa o do turno anterior, e issue citada não o troca; sem saber qual, `pr_revisado` fica só com o número. `"pedir_veredito": true` no `config.json` (desligado por padrão)
pede a linha ao `yabook:revisor-as-cegas` na abertura; revisão feita por papel genérico
não recebe o pedido, e a linha dela só é lida quando a ação é `revisar` ou o rótulo começa por revis, review, audit, confer, critic ou valid.

O log bruto (`hook-stats.jsonl`) continua só na máquina.

`yabook metricas` e a aba Métricas também mostram as issues concluídas no
período (último movimento para Concluído), calculadas na leitura a partir dos
registros de todas as máquinas: horas, tokens e rodadas somados da árvore da
issue, agentes e trocas de agente ou conversa entre rodadas seguidas. Cada
`task retomar` conta como troca que o aviso não resolveu sozinho; o resto é a
parcela de trocas resolvidas só com o aviso. As medianas por Size usam só as
issues com o dado. O tempo da issue ao merge sai dos eventos do quadro, em
minutos: da criação ao início (Em andamento), do início ao PR aberto (coluna de
validação), do PR ao merge (Concluído) e o ciclo inteiro, com mediana e p90.
Trecho de fase pulada fica fora da amostra.

A tela Decisões reúne o "Você decide" e a pergunta final dos chats desta máquina, os
cards com `aguardando` Você e as perguntas da fila. A recomendação é lida da frase
`Recomendo …` junto da pergunta. Dá para deixar uma decisão para depois; a
escolha vale nesta máquina. Descartar tira a decisão da lista, do número e do aviso, sem responder ao chat nem mexer no card;
vale em todas as máquinas (`decisoes/<máquina>.jsonl` no Tasks, só com a chave e a hora) e tem volta em "Descartadas".
A mesma pergunta repetida pelo chat continua descartada, até a pessoa falar nele e a pergunta vir de novo.
"Entregas sem PR", no fim e fora do número, são as branches prontas que nenhum remoto tem. Com o quadro ligado, cada decisão nova dá um aviso do sistema, uma vez só;
o sino no topo da tela e do painel Decisões liga e desliga esse aviso neste PC, sem reiniciar o quadro
(`tasks.avisar_decisoes` na configuração), e o número no menu continua. O agente também pode
[gravar a decisão](decisoes.md) em campos curtos.

A tela Análises tem as abas Métricas e Revisões. Revisões mostra a última
`plan retro`, como foi feita, o histórico, as entregas avaliadas e as propostas,
lidas de `revisoes/` no Tasks. Toda tarefa citada no painel abre o card.
A tela Testes mostra os duelos entre jeitos de trabalhar, ao vivo e só para leitura: o que roda,
o último resultado, os anteriores, quem testa e o que vem depois. Lê `~/.local/share/yabook/duelo`, ou a
pasta em `tasks.duelos`. No `duelo.json`, `titulo` e `pergunta` trocam o texto padrão, e `efeito` diz o que mudou no YABook.

A aderência ao fluxo conta os PRs integrados no período nos repositórios das
issues dos cards: fluxo completo quando o PR fecha issue com Size e card, sai de
branch com o número da issue e entra por squash `Título (#PR)` ou merge commit.
Passos pulados: PR sem issue, issue sem Size, issue sem card, branch sem o número
da issue, merge fora do padrão e commit direto na branch principal; `bypass`
conta à parte. O GitHub só é consultado no `--atualizar` e no início da sessão,
em segundo plano, que gravam o retrato incremental `metricas/fluxo.json`
(números e marcas, sem títulos). O bloco Próxima retro conta, nesse retrato, os
PRs integrados depois da cobertura da última revisão.

Correções separam as apontadas pela pessoa (`correcao`) das reconhecidas pelo
agente sem a pessoa ter apontado no turno (`autocorrecao`); a proporção de
autocorreções mostra se o agente percebe os próprios erros. Correções por 100
mensagens medem a intervenção da pessoa. Reincidência é a correção parecida com
outra dos últimos 30 dias, em qualquer sessão, comparada por termos com hash no
log local `correcoes.jsonl`; reincidência alta indica prevenção que não pegou.
