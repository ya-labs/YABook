# YABook deve adaptar padrões, não instalar ferramentas

Pesquisa da [issue #422](https://github.com/ya-labs/YABook/issues/422), feita em 08/12/2026 e priorizada pela [entrevista de uso](../sessoes/2026-12-08-ciclo-de-pesquisa-externa.md#entrevista-de-uso).

**Resumo**
- Nenhuma ferramenta externa deve virar dependência: pesam em RAM, exigem nuvem ou duplicam o YABook. Copie padrões. Exceção: release-please no CI.
- Leitura: ligue já o nativo (Concise, Focus view, Plan mode comentável) e crie um "cartão de turno" opcional, checado por hook `Stop`.
- Extensão: status bar com tarefa e próximo passo, resumo da última rodada e "N rodadas não revisadas". Reduza 6 views para 2 ou 3.
- Quadro: card compacto, chips e linhas por projeto ou demanda, concluídos ocultos pela data de conclusão, idade no status.
- Memória: log de injeção e uso mais conjunto-ouro local dão ao agente três números (hit rate, tokens por recordação útil, precisão@k).
- Tokens: meça antes (`/usage`, `/context`, `hook-stats.jsonl` com sessão e tokens). Depois corte a frase fixa por prompt e a injeção em ferramentas.

**Ponto de partida corrigido** (o pedido subestimava o estado atual; fonte: leitura do repositório registrada nas notas)
- **Extensão do VS Code (v0.10.1)** já tem 6 tree views (Sincronização, Memória, Tarefa ativa, Ajuda e atalhos, Comandos, Alterações do agente), diff por rodada e por sessão com o multi-diff nativo (`vscode.changes`, `vscode.diff`), explicações por bloco como comentários (Comments API e `explain.json`) e um item de status bar só com o estado do sync. Tem ainda um webview de memória sem `retainContextWhenHidden` e sync a cada 15 min por `setInterval`.
- **YABook Memory** já documenta busca híbrida opcional via Ollama no comando `search` (FTS5, relações e `--model`). O hook por prompt parece só léxico (hipótese, não verificado no código).

**Como ler.** Fatos têm link. "Hipótese" marca inferência. Esforço (P ≈ até 1 dia; M ≈ 1 a 5 dias) e RAM são estimativas, não medições. Os artigos arXiv citados são preprints.

## 1. Menos leitura: o nativo corta metade, um cartão de turno fecha o resto

**Fatos-chave**
- O estilo **Concise** abre com o resultado, corta preâmbulo, narração e recap, e mantém completos erros, testes com falha, alertas de segurança e confirmações destrutivas ([Output styles](https://code.claude.com/docs/en/output-styles)).
- Estilo é pedido, não garantia: a doc indica hook para garantir. Plugins distribuem estilos, e `force-for-plugin` sobrescreve a escolha da pessoa ([Output styles](https://code.claude.com/docs/en/output-styles)).
- O hook `Stop` recebe `last_assistant_message` e pode devolver `systemMessage` ([Hooks](https://code.claude.com/docs/en/hooks)).
- Não há estudo controlado sobre tamanho da resposta do agente e carga cognitiva. A base é a NN/g: o mais importante primeiro, em blocos escaneáveis ([NN/g](https://www.nngroup.com/articles/f-shaped-pattern-reading-web-content/)).

| Item | O que é | Recomendação | Esforço | RAM / manutenção |
|---|---|---|---|---|
| Concise + Focus view | Estilo nativo curto; chat sem ruído de ferramentas e thinking | **Adotar** | P | Nula / nula |
| Plan mode comentável | Plano abre como Markdown com comentários inline | **Adotar** (issues com plano) | P | Nula / nula |
| Cartão de turno | `Resultado` · `Mudou` (até 3 links) · `Você decide` (se houver) · `Próxima etapa`; commit sugerido em bloco final; exceções do Concise mantidas | **Adaptar** como estilo opcional do plugin, sem `force-for-plugin` | P–M | Nula; poucos tokens de input, com cache / baixa |
| Hook `Stop` verificador | Lê `last_assistant_message`; fora do contrato, mostra `systemMessage` | **Adaptar** (avisar, não bloquear) | P | Processo Python curto por turno / baixa |
| Resposta primeiro | Veredito antes; em decisão de julgamento, uma linha de porquê | **Adotar** (regra do cartão) | P | Nula |
| Subagentes para explorar | Exploração longa volta como resumo | **Adotar** (orientação da skill) | P | Custa tokens, não RAM |
| Sinal só quando há ação | Ponto azul/laranja nativo; hook `Notification` em `permission_prompt` e `agent_needs_input` | **Adotar** o nativo; **estudar** toast | P | Nula |
| Paridade no Codex | `model_verbosity = "low"`, `hide_agent_reasoning`, `notify` com a última mensagem | **Adotar** (template de config) | P | Processo curto / baixa |
| `MessageDisplay` | Reescreve só o texto exibido na tela | **Estudar** | M | Processo por lote; suporte no VS Code não confirmado |
| Voz de uma frase | TTS do sistema lê "Resultado" ou "Você decide"; hook `async`; desligado por padrão | **Estudar** | P–M | Transitório; não medido |

**Ignorados:** ccstatusline (Node ou Bun; status line sem suporte documentado na extensão), notificação no celular (ntfy e afins: serviço externo), projetos de TTS da comunidade (duplicam um hook), instalar o i-have-adhd (concorre com o contrato; copiar só as regras), `footerLinksRegexes` até confirmar suporte no VS Code.

## 2. Quadro cheio: agrupar, compactar e esconder o concluído

**Fatos-chave**
- Linear, GitHub Projects, Jira, Plane e Backlog.md oferecem linhas agrupadas (swimlanes) e filtro por valor: é padrão consolidado ([Linear](https://linear.app/docs/display-options), [GitHub](https://docs.github.com/en/issues/planning-and-tracking-with-projects/customizing-views-in-your-project/customizing-the-board-layout)).
- O limite de coluna do GitHub só destaca; não bloqueia ([GitHub](https://docs.github.com/en/issues/planning-and-tracking-with-projects/customizing-views-in-your-project/customizing-the-board-layout)).
- O Jira oculta concluídos pela data de atualização, e itens editados reaparecem ([Atlassian](https://support.atlassian.com/jira/kb/kanban-board-shows-or-hides-completed-work-unexpectedly-in-jira-cloud/), resumo de busca). Lição: use a data de conclusão.
- NN/g: cor não deve codificar quantidade; combine cor com forma; cerca de 4,5% das pessoas têm deficiência de visão de cores ([NN/g](https://www.nngroup.com/articles/dashboards-preattentive/)).
- Lacuna: não há estudo empírico sobre kanban com muitos cards, e o web app atual não foi auditado nas notas.

| Item | O que é | Recomendação | Esforço | RAM / manutenção |
|---|---|---|---|---|
| Card compacto | Título, chip do projeto, demanda e Size em pontos; resto em hover ou painel; campos vazios ocultos | **Adotar** | P–M | ≈ 0 (JS/CSS) / baixa |
| Linhas por projeto, demanda ou épico | Swimlanes colapsáveis; grupos vazios ocultos; estado salvo no navegador | **Adotar** | M | ≈ 0 / baixa |
| Chips de filtro e visões na URL | Um clique filtra projeto ou demanda; 3 a 5 atalhos fixos (Hoje, Aguardando) | **Adotar** | P | ≈ 0 / baixa |
| Concluídos ocultos | Só hoje ou últimos N dias, pela data do evento de conclusão; link "ver todos" | **Adotar** | P | ≈ 0 / baixa |
| Idade no status | Badge "há N d" calculado dos eventos JSONL; esmaece acima do limiar | **Adotar** | P–M | ≈ 0 / baixa |
| WIP suave | Limite por coluna que só destaca; soma de Size no cabeçalho | **Adotar** | P | ≈ 0 / baixa |
| Uma cor só | Faixa e rótulo por projeto; vermelho com ícone só para prazo vencido | **Adotar** (convenção) | P | ≈ 0 / nula |
| "Algum dia" e "Aguardando" | Tira do quadro padrão o que não dá para fazer agora | **Adaptar** (Things, Backlog.md) | P | ≈ 0 / baixa |
| Timesheet com lacunas visíveis | Atividade de agente sem tarefa em destaque, atribuição em um clique; limiar de inatividade | **Adaptar** (Toggl) | M | ≈ 0 / baixa |
| Tarefa ativa explícita | Iniciar e pausar no card como sinal principal de atribuição | **Adaptar** (Timewarrior) | M | ≈ 0 / baixa |
| Agente no card | Badge "agente ativo há X min"; `TaskCreated`/`TaskCompleted` viram eventos da tarefa ativa, nunca cards | **Adaptar** | P–M | ≈ 0 / média (API de hooks muda) |
| Urgência explicável | Ordenação opcional que mostra os termos (prazo +, aguardando −, idade +) | **Estudar** (Taskwarrior) | M | ≈ 0 / média (ajustar pesos) |

**Ignorados:** ActivityWatch (servidor e watchers residentes), Super Productivity (Electron), WakaTime e Toggl (nuvem e conta), Backlog.md e Task Master como dependência (Node ou Bun; Task Master exige chave de LLM e tem Commons Clause), Vibe Kanban (em descontinuação), MCP próprio do Tasks, `CLAUDE_CODE_TASK_LIST_ID` (não oficial), efeitos decorativos.

## 3. Diffs e extensão: sinais ambientes valem mais que painéis novos

**Fatos-chave**
- Desde a v2.1.283, o modo inicial do Claude Code no VS Code é **Auto**. Aceitar ou rejeitar por mudança só aparece no Manual e some acima de 100 mudanças ([VS Code](https://code.claude.com/docs/en/vs-code)).
- **Review Session Changes** omite arquivos alterados só por shell, e os checkpoints rastreiam só edições do próprio Claude ([VS Code](https://code.claude.com/docs/en/vs-code)).
- **Mark as Reviewed** existe só na janela Agents do VS Code e zera se o arquivo mudar ([Review edits](https://code.visualstudio.com/docs/copilot/chat/review-code-edits)).
- Guia de UX do VS Code: status bar com texto curto, sem cores e com um item; poucas views; tree item não é botão; webview é "resource heavy" ([Status bar](https://code.visualstudio.com/api/ux-guidelines/status-bar), [Views](https://code.visualstudio.com/api/ux-guidelines/views), [Webview](https://code.visualstudio.com/api/extension-guides/webview)).
- Hipótese: no modo Auto quase não aparece diff no chat. Por isso o diff do YABook é a peça de maior valor.

| Item | O que é | Recomendação | Esforço | RAM / manutenção |
|---|---|---|---|---|
| Status bar "tarefa · próximo passo" | Substitui o item de sync (sync vai ao tooltip ou aparece só em erro); clique abre Quick Pick | **Adotar** | P | Desprezível (watcher já existe) / baixa |
| Resumo da última rodada | Hook `Stop` grava o início e a "Próxima etapa" de `last_assistant_message`; aparece no topo da view e no tooltip | **Adotar** (sem LLM) | P–M | Desprezível / baixa |
| "N rodadas não revisadas" | Badge na view de alterações ou sufixo na status bar | **Adotar** | P | Desprezível / baixa |
| Marcar como revisado | Hash do conteúdo revisado por arquivo; zera se o arquivo mudar | **Adaptar** (VS Code Agents) | M | Baixa / baixa a média |
| "Mudou desde que olhei" | Diff entre o ponto revisado da tarefa e o worktree; via Git, inclui mudanças de shell | **Adaptar** (Cline) | M | Baixa / média (snapshots) |
| Explicações com atenção | Campo `atencao` no `explain.json`: abre "alta", recolhe "rotina"; contador "3 de 7"; copia `@arquivo#linhas` para o chat | **Adaptar** (Cline, Codex `/review`) | M | Desprezível / baixa |
| Ordem dos arquivos | Fonte, depois testes, depois docs | **Adotar** (VS Code 1.149) | P | Nula |
| Menos views | De 6 para 2 ou 3 ("Agora", "Alterações do agente", Memória recolhida); Sync, Ajuda e Comandos vão para Quick Pick | **Adotar** | P–M | Reduz / menor |
| Sync sem intervalo fixo | Sync na abertura e sob demanda; intervalo maior | **Adaptar** | P | Ganho provável, não medido |
| Review Session Changes | Diff nativo da sessão inteira | **Adotar** o nativo; não duplicar | P | Nula |
| Sinais extras no editor | Fila de perguntas do fluxo YABook; CodeLens "alterado na rodada N" | **Estudar** | M | CodeLens custa CPU por arquivo aberto |

**Diferencial (hipótese):** nenhuma ferramenta pesquisada liga diff, issue e próximo passo. A extensão deve mostrar só o que o Claude Code não sabe: tarefa, próximo passo e estado de revisão.

**Ignorados:** view de PR e CI (GitHub Pull Requests e Actions já cobrem), kanban de agentes (GitLens e nativo), notificação ao fim da rodada, webviews novos, walkthrough, Git Graph e Git History (sem versão desde 2021 e 2023), revisores em nuvem (CodeRabbit, Bugbot), copiar a UI de aceitar e rejeitar dos agentes (instável no Cursor; Roo Code arquivado), difftastic e delta na extensão.

## 4. Memória: medir a recuperação antes de sofisticar a escrita

**Fatos-chave**
- O método de recuperação moveu cerca de 20 pontos no LoCoMo (57,1% a 77,2%); a estratégia de escrita, 3 a 8 ([arXiv 2603.02473](https://arxiv.org/abs/2603.02473)).
- Com a recuperação certa, agentes agiram sobre o valor correto só 55% das vezes. Stores com update-on-write ficaram entre 0,70 e 1,00 em fatos atualizados ([MERIT, arXiv 2609.05441](https://arxiv.org/abs/2609.05441)).
- Poucos distratores difíceis já derrubam o desempenho ([arXiv 2605.10828](https://arxiv.org/pdf/2605.10828)).
- A auto memory do Claude Code usa índice `MEMORY.md` (até 200 linhas ou 25 KB) e lê tópicos sob demanda ([Memory](https://code.claude.com/docs/en/memory)). O Codex não gera memória de chats que usaram MCP ou web (`memories.disable_on_external_context`) ([Codex Memories](https://learn.chatgpt.com/docs/customization/memories.md?surface=app)).
- Lacuna: não há métrica padrão de "memória injetada que foi usada" em agentes de código. LoCoMo e LongMemEval são conversacionais ([LongMemEval](https://arxiv.org/abs/2410.10813)).

| Item | O que é | Recomendação | Esforço | RAM / manutenção |
|---|---|---|---|---|
| Log de injeção e uso | Por prompt: IDs injetados, nota e tokens; no `Stop`, marca os usados (ID, título ou termos na resposta) | **Adotar** | M | Arquivo local com rotação / baixa |
| Conjunto-ouro + `memory eval` | 30 a 100 casos prompt → IDs esperados, com abstenção e atualização; precisão@k, recall@k, MRR | **Adotar** | P–M | Desprezível / manter os casos |
| Três números por período | Hit rate, tokens por recordação útil, precisão@k; lista "nunca usados" alimenta o `clean-check` | **Adotar** (sai dos dois acima) | P | Nula |
| Limiar absoluto | Soma-se ao corte relativo de 60%; permite injetar nada | **Adotar** | P | Nula; corta tokens |
| Índice por padrão | Injeta ID, título e uma linha; conteúdo via `retrieve` | **Adaptar** (auto memory) | M | Nula / média |
| Validade temporal | `valid_from`, `invalidated_at`, `superseded_by`; superados fora da busca | **Adaptar** (modelo Graphiti, sem dependência) | P–M | Nula / baixa |
| Proveniência externa | Sessão com web ou MCP gera só proposta; varredura local de segredos | **Adaptar** (Codex) | P | Nula / baixa |
| Busca léxica melhor | Pesos BM25 por coluna, sinônimos pt↔en curados, stemming leve | **Adotar** | M | Desprezível (stdlib) |
| Convivência com memórias nativas | Decidir entre desligar `autoMemoryEnabled` por projeto ou importar | **Adaptar** | P | Nula; risco de tokens em dobro (hipótese) |
| `clean-check` contra AGENTS.md | Aponta registros que duplicam ou contradizem regras | **Adotar** | P | Nula |
| Sonda com e sem memória | A/B com juiz em amostra rara de tarefas críticas | **Estudar** | M | Dobra tokens; não RAM |
| Embeddings estáticos (Model2Vec multilíngue) | Só se o conjunto-ouro mostrar falha de paráfrase ou pt↔en | **Estudar** | M | ~30–60 MB (estim.); numpy fora da stdlib |

**Ignorados:** mem0, Graphiti/Zep, Cognee e LangMem como dependência (LLM na escrita mais banco vetorial, grafo ou Docker), basic-memory (AGPL, autoatualização a cada 24 h), servidor MCP de memória, Cline Memory Bank (lê tudo em toda tarefa), rodar LoCoMo e LongMemEval (usar só a taxonomia).

## 5. Fluxos, plugins, MCP e releases: o nicho do YABook segue livre

**Fatos-chave**
- Nenhuma ferramenta verificada junta issue com seções fixas, Project com Size, branch vinculada, commit convencional, PR com template e guardrails de Git. Os mais próximos são CCPM (Issues e worktrees) e Superpowers (método completo) ([CCPM](https://github.com/automazeio/ccpm), [Superpowers](https://github.com/obra/superpowers)). Conclusão das notas, não de fonte única.
- Plugins do Claude Code têm `${CLAUDE_PLUGIN_DATA}` (persiste entre atualizações; `${CLAUDE_PLUGIN_ROOT}` muda a cada versão), `bin/` no PATH, `userConfig` e `claude plugin validate --strict` ([Plugins reference](https://code.claude.com/docs/en/plugins-reference)).
- `PreToolUse` aceita `permissionDecision` `allow`, `deny`, `ask` ou `defer` ([Hooks](https://code.claude.com/docs/en/hooks)).
- Custo de MCP: o Task Master declara ~21.000 tokens para 36 ferramentas e ~5.000 para 7, cerca de 580 por ferramenta ([Task Master](https://github.com/eyaltoledano/claude-task-master)).
- O release-please abre release PR com CHANGELOG, atualiza versões em arquivos arbitrários (`extra-files` com `jsonpath`) e cria tag e Release no merge ([release-please](https://github.com/googleapis/release-please), [customizing](https://github.com/googleapis/release-please/blob/main/docs/customizing.md)).

| Item | O que é | Recomendação | Esforço | RAM / manutenção |
|---|---|---|---|---|
| release-please | Release PR com CHANGELOG; bump nos `plugin.json` (Claude e Codex), `marketplace.json` e `package.json`; `.vsix` anexado à Release | **Adotar** | P–M | Só CI / baixa; versões vinculadas pedem prova de conceito |
| Validação no CI | `claude plugin validate --strict` + `claude plugin eval` | **Adotar** | P | Só CI / baixa |
| `${CLAUDE_PLUGIN_DATA}` | Estado de Tasks e Memory fora da pasta versionada do plugin | **Adotar** (se hoje estiver dentro; não verificado) | P–M | Nula / baixa |
| Reinjeção após compactar | `SessionStart`/`PostCompact` só com branch, issue e modo | **Adotar** | P | Nula / baixa |
| `permissionDecision: "ask"` | Pede confirmação em vez de negar nos casos ambíguos | **Adotar** | P | Nula / baixa |
| CLI `yabook` em `bin/` | Operações determinísticas com saída JSON, sem custo de contexto | **Adaptar** | P–M | Nula / baixa |
| `userConfig` | Opções (Project, modo padrão) em `/config` | **Adaptar** | P–M | Nula / baixa |
| Cerimônia pelo Size | Size 1–2 sem `plan`; 4–5 com `plan` e revisão (hipótese, inspirada no BMAD) | **Adaptar** | P | Nula |
| Marketplace local + marketplace de repositório do Codex | Substituto parcial do script de sync | **Estudar** (prova de conceito no Windows) | M | Reduz, se funcionar |
| Guardrails da comunidade | Casos do cc-safety-net e do git-guardrails viram testes dos hooks | **Estudar**; não coinstalar | P | Nula |
| Ideias de CCPM e OpenSpec | Sub-issues para pacotes (checar a regra sem checklists); consolidar decisões do plano ao fechar a issue | **Estudar** | M | Média (API de sub-issues) |
| MCP do YABook | Só se surgir cliente fora de Claude Code e Codex; até 5 ferramentas, leitura por padrão | **Estudar** e adiar | M | Processo extra; ~3 mil tokens por sessão (estim.) |

**Ignorados:** Spec Kit, OpenSpec, BMAD, Kiro e Agent OS como dependência (pesados ou fora do GitHub; ficam ideias pontuais), Task Master (Commons Clause, chave de LLM), Superpowers coinstalado por padrão (conflito de gatilhos, hipótese), GitHub MCP (o `gh` basta), Changesets, semantic-release e conventional-changelog avulso, Roo Code e Cline Memory Bank.

## 6. Custo e tokens (insumo do próximo ciclo): medir o que os hooks injetam

**Fatos-chave**
- Texto de hook entra como `<system-reminder>` anexado. Não quebra o cache, mas é relido a preço de cache read em todo request seguinte, inclusive cada chamada de ferramenta, até `/compact` ou `/clear` ([Prompt caching](https://code.claude.com/docs/en/prompt-caching), [Hooks](https://code.claude.com/docs/en/hooks)).
- Nenhuma ferramenta atribui tokens ao texto injetado por hooks. O OpenTelemetry só tem um span beta com a duração ([Monitoring](https://code.claude.com/docs/en/monitoring-usage)).
- Output custa 5 vezes o input (Opus 5.5: US$ 20 contra US$ 4 por MTok), e thinking conta como output ([Pricing](https://platform.claude.com/docs/en/about-claude/pricing), [Costs](https://code.claude.com/docs/en/costs)).
- No YABook hoje (código lido nas notas): o `UserPromptSubmit` sempre injeta uma frase fixa; o `SessionStart` vai até 6.500 caracteres; o `hook-stats.jsonl` grava caracteres por evento, sem sessão.
- Benchmark de praticante, execução única: CLAUDE.md curto cortou ~40%; RTK cortou 0% numa tarefa com pouca saída de shell ([ComputingForGeeks](https://computingforgeeks.com/reduce-claude-code-token-usage-tools/)).
- Ordem de grandeza (hipotética): 30 prompts × 1.000 tokens injetados, em ~300 requests, somam ~4,5 M tokens de cache read, ou ~US$ 0,90 no Opus 5.5, mais ~US$ 0,24 de escrita.

| Item | O que é | Recomendação | Esforço | RAM / manutenção |
|---|---|---|---|---|
| **Medir** | | | | |
| `/usage` + `/context` | Custo, acerto de cache, atribuição a plugins e skills; peso do contexto fixo | **Adotar** (baseline e rotina semanal) | P | Nula |
| `hook-stats.jsonl` enriquecido | Hash da sessão, tokens estimados (bytes/4) e componente (fixo, memória, tasks); relatório `$yabook usage` cruza com o `usage` do transcript | **Adaptar** | M | Baixa a média (formato do transcript pode mudar; hipótese) |
| A/B roteirizado | `claude -p --output-format json`, hooks ligados e desligados, 5 a 10 tarefas × 3 execuções | **Adaptar** | M | Baixa |
| Tamanho dos fechos | Tokens médios de "Próxima etapa", commit sugerido e checkpoints | **Adotar** | P | Nula |
| ccusage | Histórico diário e por sessão de Claude Code e Codex, offline | **Adotar** como ferramenta externa recomendada (Node ou Bun; ping anônimo diário, `DO_NOT_TRACK=1`) | P | Nula no YABook |
| OpenTelemetry (`console`) | Custo por `prompt.id` e bytes por resultado de ferramenta; no Codex, `turn.token_usage` | **Estudar** (só no experimento) | M | Baixa |
| **Reduzir** | | | | |
| Injeção só com delta | Tira a frase fixa; prompt sem novidade sai vazio | **Adotar** | P | Baixa |
| Ferramentas em silêncio | `PreToolUse`/`PostToolUse` sem `additionalContext` no caso comum; `matcher` e `if` estreitos | **Adotar** | P | Baixa |
| Texto como fato | Sem tom de comando: evita defesas contra prompt injection e encurta | **Adotar** | P | Nula |
| `SessionStart` curto e estável | Sem valores voláteis no topo; o específico vai para references; mínimo após `compact` | **Adaptar** | P | Baixa |
| Fechos curtos | "Próxima etapa" em uma linha, sem repetir estado; Concise recomendado (seção 1) | **Adaptar** | P | Baixa |
| Contexto estático enxuto | AGENTS.md abaixo de 200 linhas, SKILL.md abaixo de 500; teste automático de linhas e tokens | **Adotar** | P | Baixa |
| Higiene de cache no manual | `/clear` entre tarefas; não trocar modelo ou effort no meio; nada de `model:` diferente em skill | **Adotar** | P | Baixa |
| Paridade no Codex | `model_verbosity = "low"`, perfis e `project_doc_max_bytes` no guia | **Adaptar** | P | Baixa |

**Métricas do ciclo:** % do input atribuível ao YABook, acerto de cache, tokens por recordação útil, tokens médios dos fechos e custo por tarefa no A/B.

**Sequência:** medir (`/usage`, `hook-stats` enriquecido, fechos) → baseline A/B → delta, ferramentas em silêncio, texto como fato → `SessionStart`, índice de memória (seção 4), contexto estático, fechos → repetir o A/B. Hipótese a validar: prompt, ferramentas e memória concentram a maior parte do custo atribuível ao YABook.

**Ignorados:** reimplementar filtro de saída (RTK já em uso), MCPs de indexação ou com dezenas de ferramentas (manifesto de ~4 a 11 mil tokens), plugins de "token optimizer" de terceiros (um com licença PolyForm Noncommercial), statusline de custo dentro do YABook.

## Candidatos a issue

Ordem por retorno sobre esforço. Esforço estimado.

| # | Proposta | Área | Esforço |
|---|---|---|---|
| 1 | Documentar a configuração de leitura curta: Concise, Focus view, Plan mode comentável e Review Session Changes | skill/plugin | P |
| 2 | Medir o custo do YABook: `hook-stats.jsonl` com sessão, tokens e componente, relatório `$yabook usage` e baseline A/B | skill/plugin | M |
| 3 | Cortar injeção recorrente: só delta por prompt, ferramentas em silêncio, texto como fato (mede o ganho com a issue 2) | skill/plugin | P |
| 4 | Status bar com tarefa ativa e próximo passo, mais resumo da última rodada via `Stop` | extensão | P–M |
| 5 | Cartão de turno como estilo opcional do plugin, com hook `Stop` que avisa fora do contrato | skill/plugin | P–M |
| 6 | Quadro legível: card compacto, chips por projeto e demanda, concluídos ocultos pela data de conclusão | Tasks | P–M |
| 7 | Avaliar a memória: log de injeção e uso, `memory eval` com conjunto-ouro e limiar absoluto | Memory | M |
| 8 | Revisão com estado: "N rodadas não revisadas", marcar como revisado e views de 6 para 2 ou 3 | extensão | M |
| 9 | Swimlanes colapsáveis, idade no status e WIP suave | Tasks | M |
| 10 | release-please, `claude plugin validate --strict` no CI e `.vsix` anexado à Release | skill/plugin | P–M |

**Fora de escopo deste ciclo:** integração com o sistema de chamados da empresa.

## Fontes (acesso em 2026-12-08)

**1. Menos leitura**
- [Claude Code: Output styles](https://code.claude.com/docs/en/output-styles)
- [Claude Code: Hooks](https://code.claude.com/docs/en/hooks)
- [Claude Code: VS Code](https://code.claude.com/docs/en/vs-code)
- [Claude Code: Status line](https://code.claude.com/docs/en/statusline)
- [Codex: configuração avançada](https://learn.chatgpt.com/docs/config-file/config-advanced)
- [i-have-adhd: README](https://raw.githubusercontent.com/ayghri/i-have-adhd/main/README.md)
- [ccstatusline](https://github.com/sirmalloc/ccstatusline)
- [NN/g: F-shaped pattern](https://www.nngroup.com/articles/f-shaped-pattern-reading-web-content/)
- [Product Hunt: why your coding agent buries the answer](https://www.producthunt.com/p/general/why-your-coding-agent-buries-the-answer-and-when-telling-it-not-to-backfires)

**2. Quadro**
- [Linear: Display options](https://linear.app/docs/display-options)
- [Linear: Board layout](https://linear.app/docs/board-layout)
- [Linear: Time in status](https://linear.app/changelog/2026-01-29-time-in-status)
- [GitHub Docs: Customizing the board layout](https://docs.github.com/en/issues/planning-and-tracking-with-projects/customizing-views-in-your-project/customizing-the-board-layout)
- [Atlassian: Kanban board shows or hides completed work](https://support.atlassian.com/jira/kb/kanban-board-shows-or-hides-completed-work-unexpectedly-in-jira-cloud/)
- [NN/g: Dashboards and preattentive attributes](https://www.nngroup.com/articles/dashboards-preattentive/)
- [Things: listas Today, Upcoming, Anytime e Someday](https://culturedcode.com/things/support/articles/4001304/)
- [Taskwarrior: Urgency](https://taskwarrior.org/docs/urgency/)
- [Timewarrior: Taskwarrior integration](https://timewarrior.net/docs/taskwarrior/)
- [Toggl: Timeline](https://support.toggl.com/timeline)
- [Backlog.md](https://github.com/MrLesk/Backlog.md)
- [Task Master AI](https://github.com/eyaltoledano/claude-task-master)
- [ActivityWatch](https://github.com/ActivityWatch/activitywatch)
- [Super Productivity](https://github.com/johannesjo/super-productivity)
- [Vibe Kanban](https://github.com/BloopAI/vibe-kanban)
- [Claude Code: Hooks](https://code.claude.com/docs/en/hooks)

**3. Diffs e extensão**
- [Claude Code: VS Code](https://code.claude.com/docs/en/vs-code)
- [VS Code: Review and revert agent changes](https://code.visualstudio.com/docs/copilot/chat/review-code-edits)
- [VS Code: Updates (1.149)](https://code.visualstudio.com/updates)
- [VS Code UX: Status Bar](https://code.visualstudio.com/api/ux-guidelines/status-bar)
- [VS Code UX: Views](https://code.visualstudio.com/api/ux-guidelines/views)
- [VS Code UX: Notifications](https://code.visualstudio.com/api/ux-guidelines/notifications)
- [VS Code API: Webview](https://code.visualstudio.com/api/extension-guides/webview)
- [Cline: Explain Changes](https://docs.cline.bot/features/slash-commands/explain-changes)
- [Cline: Checkpoints](https://docs.cline.bot/features/checkpoints)
- [Codex: Review](https://developers.openai.com/codex/app/review)
- [GitLens: Home view](https://help.gitkraken.com/gitlens/home-view/)
- [GitHub Pull Requests (Marketplace)](https://marketplace.visualstudio.com/items?itemName=GitHub.vscode-pull-request-github)
- [GitHub Actions (Marketplace)](https://marketplace.visualstudio.com/items?itemName=GitHub.vscode-github-actions)
- [CodeRabbit: IDE review](https://docs.coderabbit.ai/ide/review)
- [Git Graph (Marketplace)](https://marketplace.visualstudio.com/items?itemName=mhutchie.git-graph)
- [Git History (Marketplace)](https://marketplace.visualstudio.com/items?itemName=donjayamanne.githistory)
- [Fórum Cursor: interface de revisão sumindo](https://forum.cursor.com/t/agent-mode-no-longer-shows-review-accept-interface-and-applies-file-changes-automatically-after-recent-update/152581)
- [Roo Code (repositório arquivado)](https://github.com/RooCodeInc/Roo-Code)
- [difftastic](https://github.com/Wilfred/difftastic)
- [delta](https://github.com/dandavison/delta)

**4. Memória**
- [Claude Code: Memory](https://code.claude.com/docs/en/memory)
- [Codex: Memories](https://learn.chatgpt.com/docs/customization/memories.md?surface=app)
- [arXiv 2603.02473: recuperação vs. utilização](https://arxiv.org/abs/2603.02473)
- [arXiv 2609.05441: MERIT](https://arxiv.org/abs/2609.05441)
- [arXiv 2605.10828: distratores](https://arxiv.org/pdf/2605.10828)
- [arXiv 2410.10813: LongMemEval](https://arxiv.org/abs/2410.10813)
- [Graphiti](https://github.com/getzep/graphiti)
- [mem0: State of AI agent memory 2026](https://mem0.ai/blog/state-of-ai-agent-memory-2026)
- [basic-memory](https://github.com/basicmachines-co/basic-memory)
- [Cognee](https://github.com/topoteretes/cognee)
- [LangMem](https://github.com/langchain-ai/langmem)
- [Servidor MCP de memória](https://github.com/modelcontextprotocol/servers/tree/main/src/memory)
- [Cline: Memory Bank](https://docs.cline.bot/prompting/cline-memory-bank)
- [Model2Vec](https://github.com/MinishLab/model2vec)
- [potion-multilingual-128M](https://huggingface.co/minishlab/potion-multilingual-128M)

**5. Fluxos, plugins, MCP e releases**
- [GitHub Spec Kit](https://github.com/github/spec-kit)
- [OpenSpec](https://github.com/Fission-AI/OpenSpec)
- [BMAD Method](https://github.com/bmad-code-org/BMAD-METHOD)
- [Kiro: Hooks](https://kiro.dev/docs/hooks/)
- [Agent OS](https://github.com/buildermethods/agent-os)
- [CCPM](https://github.com/automazeio/ccpm)
- [Superpowers](https://github.com/obra/superpowers)
- [Claude Code: Plugins reference](https://code.claude.com/docs/en/plugins-reference)
- [Claude Code: Hooks](https://code.claude.com/docs/en/hooks)
- [OpenAI: Build plugins (Codex)](https://developers.openai.com/codex/plugins/build/)
- [cc-safety-net (Socket)](https://socket.dev/npm/package/cc-safety-net)
- [git-guardrails (AI Hero)](https://www.aihero.dev/this-hook-stops-claude-code-running-dangerous-git-commands)
- [GitHub MCP Server](https://github.com/github/github-mcp-server)
- [Task Master AI](https://github.com/eyaltoledano/claude-task-master)
- [release-please](https://github.com/googleapis/release-please)
- [release-please: customizing](https://github.com/googleapis/release-please/blob/main/docs/customizing.md)
- [Open VSX: Publishing extensions](https://github.com/eclipse/openvsx/wiki/Publishing-Extensions)

**6. Custo e tokens**
- [Claude Code: Manage costs](https://code.claude.com/docs/en/costs)
- [Claude Code: Monitoring](https://code.claude.com/docs/en/monitoring-usage)
- [Claude Code: Prompt caching](https://code.claude.com/docs/en/prompt-caching)
- [Claude Code: Context window](https://code.claude.com/docs/en/context-window)
- [Claude Code: Hooks](https://code.claude.com/docs/en/hooks)
- [Claude: Pricing](https://platform.claude.com/docs/en/about-claude/pricing)
- [Claude: Skills best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
- [Blog: Prompt caching is everything](https://claude.dev/blog/lessons-from-building-claude-code-prompt-caching-is-everything/)
- [ccusage](https://github.com/ccusage/ccusage)
- [RTK](https://github.com/rtk-ai/rtk)
- [ComputingForGeeks: reduce Claude Code token usage](https://computingforgeeks.com/reduce-claude-code-token-usage-tools/)
- [Codex: configuração avançada](https://learn.chatgpt.com/docs/config-file/config-advanced)
