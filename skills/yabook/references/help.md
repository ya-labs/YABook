# Help

Use para `$yabook help`. Help nunca executa comandos, resolve workspace ou
altera estado.

## Índice geral

- contexto: `load`, `status`, `diagnose`;
- planejamento: `init`, `discuss`, `plan`;
- conversa: `steps`, `mode`, `resume`;
- execução: `dev`, `do`, `apk`, `bypass`;
- GitHub: `issue`, `branch`, `commit`, `pr`, `release`;
- qualidade: `check`, `review`, `docs`;
- revisão: `diff`, `diff explain [arquivo]` (alterações do agente na sessão);
- plugin instalado: `sync` (comparar), `do sync` (atualizar automaticamente).
- tarefas: `task`;
- métricas: `metricas` (painel do YABook);
- problemas do YABook: `observador` (rodada só de leitura sobre conversas passadas);
- memória: `memory`, `memory index|context|retrieve|search|show|add|edit|forget|review|recent|clean` (faxina), `do memory [id]` (manual/pendências), `do memory policy automatic|manual` (política local). `memory source add` configura fontes compartilhadas; `do memory sync` sincroniza e incorpora novidades após curadoria do agente, conforme a política da fonte. Aprendizado cotidiano segue a política sem aprovação individual.

Para tópico específico, carregue somente:

- planejamento: [help/plan.md](help/plan.md);
- um comando, para a pessoa: [help/comandos/](help/comandos/), arquivo com o nome do comando, sem do;
- comandos: [help/commands.md](help/commands.md);
- objetivo em linguagem natural: [help/objectives.md](help/objectives.md).

`dashboard` é um tópico reconhecido de help. Ele continua somente leitura e
deve explicar o recurso, os comandos para gerar/abrir e os limites do painel.

Se o tópico for desconhecido, sugira até três comandos próximos sem inventar
novos comandos.
