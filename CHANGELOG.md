# Changelog

## [0.21.0](https://github.com/ya-labs/YABook/compare/v0.20.0...v0.21.0) (2026-12-17)


### Features

* aplicar o novo tema visual ao Tasks ([68e1ca6](https://github.com/ya-labs/YABook/commit/68e1ca6c6f8510e09aa03fdfd0d1fcae2440bcec))
* automatiza o rascunho da plan retro ([4919470](https://github.com/ya-labs/YABook/commit/491947072f568d8a858ba4a30febf94630393687))
* configura travas de processo por repositório ([1364b2d](https://github.com/ya-labs/YABook/commit/1364b2dd856bcf0b9334b93ccded6b91a3c7eeb8))
* direciona lembretes por máquina, tarefa, épico, agente ou conversa ([acbe5de](https://github.com/ya-labs/YABook/commit/acbe5deb93116d24477d4e461c9f4af2e120895c)), closes [#609](https://github.com/ya-labs/YABook/issues/609)
* herda história da sessão ao criar tarefa de issue ([5612276](https://github.com/ya-labs/YABook/commit/56122766f01d3b54a3133fad65e98425c8eb10ee))
* lembrar registro de decisões no card ([a485090](https://github.com/ya-labs/YABook/commit/a48509088922ce4155a1db7582107f2986062994))
* linkar a issue e alternar filtros pelos códigos do card ([9c42fe4](https://github.com/ya-labs/YABook/commit/9c42fe4bd6c296dbb1ba4b79c8376dfa7e5b5189))
* melhorar filtros e navegação no quadro de tarefas ([0280400](https://github.com/ya-labs/YABook/commit/028040047cf63469797796a3572d85a3a32b71f7))
* mostra o agente no painel Agora da extensão ([a10cf38](https://github.com/ya-labs/YABook/commit/a10cf38208ea0adc9e1b42049fc649a8e34575a3)), closes [#705](https://github.com/ya-labs/YABook/issues/705)
* mostra o agente no título do chat do Claude e do Codex ([cf83490](https://github.com/ya-labs/YABook/commit/cf83490441c028bc7cf46f997cfb464e6301ca16)), closes [#695](https://github.com/ya-labs/YABook/issues/695)
* mostra o sino de lembretes no quadro do Tasks ([bf0b955](https://github.com/ya-labs/YABook/commit/bf0b955f7286c6fafb3b4d7ddc71e6f12eea2f2a)), closes [#610](https://github.com/ya-labs/YABook/issues/610)
* mostrar a atividade dos agentes no quadro e na ficha ([#614](https://github.com/ya-labs/YABook/issues/614)) ([fe9a415](https://github.com/ya-labs/YABook/commit/fe9a415208f9ae66e85e333d35e28decfb18b2a5))
* mover os identificadores para o topo do card ([89bff59](https://github.com/ya-labs/YABook/commit/89bff594a65eb899847197194a2096de36fc02d7))
* ocultar famílias de tarefas no quadro ([2ebf816](https://github.com/ya-labs/YABook/commit/2ebf81690365881549bcc0c4d761d850a50944b2))
* ocultar repositórios pelo menu do quadro ([df562c9](https://github.com/ya-labs/YABook/commit/df562c9820903a5ec865149ec40cc2d5ecbbf7b2))
* registra motivo de conclusão nas tarefas ([5db74d3](https://github.com/ya-labs/YABook/commit/5db74d3f637c96eddd8631a2d592abd56eeec387))
* simplificar navegação, filtros e recolhíveis do Tasks ([9bf0d5e](https://github.com/ya-labs/YABook/commit/9bf0d5e8b47aa50de62333cd9d2aa8a6596ea208))
* torna a sincronização recuperável e preserva o histórico do Agora ([094ec1a](https://github.com/ya-labs/YABook/commit/094ec1aba2ea6e8b331737a8d34f85c3508d0d05))
* usar o auto-merge no fluxo de PR do YABook ([#626](https://github.com/ya-labs/YABook/issues/626)) ([0880a25](https://github.com/ya-labs/YABook/commit/0880a2527e64ddf425efe006dcfc4c5e1889b18f))
* versiona os filtros salvos do quadro na base do Tasks ([ee50993](https://github.com/ya-labs/YABook/commit/ee5099300703dbf3963d5ca31972c0ff8dc24514)), closes [#704](https://github.com/ya-labs/YABook/issues/704)
* vincula memória usada à tarefa ativa ([9b577da](https://github.com/ya-labs/YABook/commit/9b577dad53e7ff20cea9401bf00554560f6e5e3a))


### Bug Fixes

* aceita Project e Size encadeados antes da branch ([7b63267](https://github.com/ya-labs/YABook/commit/7b632670427650a57e6714024418be161dff42b7)), closes [#696](https://github.com/ya-labs/YABook/issues/696)
* atualiza atividade de chats do Codex no Agora ([0ff73a9](https://github.com/ya-labs/YABook/commit/0ff73a9ac993dbeff32e303da27733961bcb9e6f))
* filtra chamados e conversas de outras máquinas no Agora ([e261e74](https://github.com/ya-labs/YABook/commit/e261e74d1096b84a76aad42bef549ec867ba249d))
* lê a branch na pasta onde o comando rodou ([9287c48](https://github.com/ya-labs/YABook/commit/9287c48e66eac7116f37621b908825ca0cb564f6)), closes [#657](https://github.com/ya-labs/YABook/issues/657)
* mostrar o nome do repositório do Gitea nos cards e no painel ([b6b1166](https://github.com/ya-labs/YABook/commit/b6b1166d0b1bbd0390a872fd82fc0924f127f8b1))
* remove bloqueio de Próxima etapa do hook Stop do Codex ([a8d9562](https://github.com/ya-labs/YABook/commit/a8d95623e8cef828b220212fb2cc3be2e3d14b8c))
* simplificar o seletor de itens ocultos no quadro ([9988b46](https://github.com/ya-labs/YABook/commit/9988b469b6857165c6d3a4b7347b329ac3c4b2cc))
* suavizar o acento das paletas no tema novo ([15639d3](https://github.com/ya-labs/YABook/commit/15639d337a3e755febaeacc8eb4dbc1352d693a0))
* tingir as telas pela paleta e restaurar o destaque das colunas ([81d494d](https://github.com/ya-labs/YABook/commit/81d494ddd7b32c289b8bb322455799e88e1afd50))
* vincula issue criada só à tarefa escolhida pela conversa ([2e2f324](https://github.com/ya-labs/YABook/commit/2e2f3242031213e1c6a173c36700ce3c208d34ae)), closes [#649](https://github.com/ya-labs/YABook/issues/649)
