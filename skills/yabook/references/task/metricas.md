# Métricas do YABook Tasks

`task metricas [--dias N] [--maquina M] [--atualizar]` lista os resumos diários
de `metricas/AAAA-MM-<máquina>.jsonl`, de todas as máquinas ou de uma.
`--atualizar` recalcula antes os dias recentes desta máquina.

Ao fim de cada turno, no mesmo commit do Tasks, o hook atualiza o resumo de
hoje e dos 7 dias anteriores com atividade, no máximo a cada 10 minutos. Cada
máquina grava só o próprio arquivo, então o sync não gera conflito e qualquer
máquina lê as métricas das outras.

Cada linha traz só contagens de um dia: eventos, erros, bloqueios por regra,
bloqueios liberados na mesma chamada até 1 h depois (`liberados`, sinal de trava
que atrapalhou) e latência p50/p95 de cada hook; anexos, anotações, links, vínculos de memória e reestimativas
feitos pelo agente, por origem (`pedida` quando a mensagem do turno pediu,
senão `espontanea`); comandos `$yabook` usados (modificador, comando e
subcomando, nunca os argumentos; pedido livre conta como `texto livre`); tokens de contexto por componente e sessões; prompts,
registros de memória injetados e usados; aprendizado da memória criado
nesta máquina (aplicado por agente, gatilho e modo automático ou pedido,
descartado e pendente); eventos, minutos e rodadas do Tasks; e
o custo do próprio cálculo (`custo_ms`). Texto de prompt, resposta ou memória
nunca entra. O log bruto (`hook-stats.jsonl`) continua só na máquina.
