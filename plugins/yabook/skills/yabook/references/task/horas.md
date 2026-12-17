# YABook Tasks: ficha de horas

Leia em `task log`, `task horas mover`, `task sheet` e ao orientar a Ficha ou a
visão Semana.

- Para usar só as horas de uma máquina na Ficha e na visão Semana, adicione
  `maquina: trabalho` à seção `ficha` do `config.yml` do repositório de dados.
  Use o valor de `tasks.machine` da máquina de trabalho. A configuração seleciona
  janelas e lançamentos manuais. Correções feitas em qualquer máquina continuam
  valendo. Sem `ficha.maquina`, a ficha usa as horas de todas as máquinas.
  Com o filtro ativo, a observação usa tarefas com horas da máquina selecionada,
  pois a data da última edição de uma tarefa não identifica sua origem.
- Código do próprio tipo ou do ancestral mais próximo; especificação sem código e
  tarefa pessoal são extras; trabalho sem código vira linha `trabalho`. Horas do
  épico ficam no projeto; eventos ou tamanho não comprovam horas de filhos.
- Na Ficha, em Editar, cada janela pode ser desconsiderada, considerada de novo ou
  movida para outra tarefa (`task horas mover --data --de --para [--janelas]`).
  Correções preservam o histórico, valem entre máquinas e não duplicam tempo.
- Em lançamentos manuais, registre o intervalo exato se informado, por exemplo
  `task log @129 --inicio 10:40 --fim 12:00 --data 2026-11-24`. A duração é
  calculada no mesmo dia. Use `24:00` como fim de um intervalo que termina
  à meia-noite e dois lançamentos para atravessar a virada.
- Na linha do tempo, intervalos manuais aparecem como **Informado**. Seus minutos
  têm prioridade sobre a captura automática. Intervalos manuais simultâneos
  dividem o minuto entre as tarefas e repetições da mesma tarefa contam uma vez.
  Lançamentos só com duração aparecem em Informado, sem posição na linha do tempo.
- **Tempo com horário** soma a captura efetiva e os minutos informados com horário.
  **Acumulado** soma as frentes automáticas simultâneas onde não há horário
  informado e inclui lançamentos sem horário. A Ficha, a Semana e o card usam
  a mesma prioridade. Esses tempos são estimativas a partir dos registros.
- `Rateado` sugere até +50% sobre a base, no máximo 1 h por código, limitado ao
  saldo de `ficha.horas_dia` (8), proporcional; não força a jornada nem reduz
  bases maiores; `ficha.arredondamento` não se aplica ao rateio. A pessoa escolhe
  os tempos no timesheet externo; o site mostra saldos, sem preencher ficha.
- Demanda tocada sob projeto capturado, sem janela própria, aparece sem captura e
  sem sugestão.
- Demanda dispensa observação; nas demais linhas ela é `Desenvolvimento: item;
  item.` com o campo `ficha` (ou o título) das tarefas do dia e as notas de `log`,
  sem datas nem números; só há cópia da observação não vazia. Preencha `ficha` ao
  criar histórias. A semana soma as sugestões diárias; confirmações antigas não
  entram nos cálculos.
