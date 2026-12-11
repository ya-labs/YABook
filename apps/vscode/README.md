# YABook para VS Code

Mostra no VS Code o que o YABook registra durante o trabalho do agente. A
extensão lê e altera dados somente pelas CLIs do YABook (`yabook_tasks.py` e
`yabook_memory.py`); regras, hooks e memória continuam no plugin.

## Agora

A visão **Agora**, a primeira da barra lateral, lista as conversas recentes de
Claude e Codex com a tarefa, o estado (trabalhando, precisa de você ou terminou)
e a última rodada no tooltip. Clique para abrir a tarefa no site. Ela lê o
registro por rodada do YABook Tasks (`yabook_tasks.py conversas`) e se atualiza
quando os arquivos mudam.

A barra de status mostra a tarefa ativa e o próximo passo; o estado do sync só
aparece ali em erro ou durante a sincronização, e o detalhe fica no tooltip.

## Tarefa ativa

No topo da barra lateral, a visão **Tarefa ativa** mostra a última tarefa
iniciada no YABook Tasks desta máquina (`local/ativa.json`): título, número,
coluna, issue e próximo passo. Clicar no título abre uma aba com os detalhes
(descrição, relatório e registro, lidos pelo `task show`); **Abrir no site do
YABook Tasks** abre o site já com o painel da tarefa. A visão se atualiza
sozinha quando a tarefa ativa muda. Com várias conversas na mesma máquina, ela
mostra a última tarefa iniciada em qualquer uma delas.

A visão também mostra, quando disponíveis, o repositório da issue, a branch atual
do workspace e o total de horas já lançadas. Os três são somente leitura: a
extensão não troca de branch nem lança horas.

Ações no título da visão: buscar tarefas, ver recentes, criar tarefa, editar o
próximo passo, alterar a coluna, ver e responder perguntas pendentes. A criação
pede tipo, título e `Size` e abre a descrição no modelo do contrato; erro de
validação mantém o documento aberto para corrigir e tentar de novo. Edições usam
a revisão lida e recusam a gravação se a tarefa mudou. O quadro completo continua
em **Abrir no site do YABook Tasks**.

## Memória

A visão **Memória** busca registros, navega pelo índice agrupado por tipo e abre
o registro selecionado. Também mostra propostas e pendências de revisão,
novidades externas trazidas pela sincronização, histórico recente e o estado
local da base (alterações sem commit e commits não publicados). A extensão não
aprova propostas, conflitos ou exclusões.

## Sincronização

A visão **Sincronização** apresenta plugin, extensão, memória e Tasks com estado,
última verificação, resultado e histórico, e permite sincronizar um componente ou
todos. Falha de um componente não oculta os demais.

## Alterações do agente

O hook do YABook guarda a versão de cada arquivo antes da primeira edição do
agente na sessão. A extensão abre essas alterações em uma única aba de diff, com
cada arquivo expansível e recolhível:

- `$yabook diff` no agente abre a última rodada (o que mudou desde a sua última
  mensagem); `$yabook diff sessao`, a sessão inteira;
- `YABook: Ver alterações da última rodada` e `YABook: Ver alterações da última
  sessão` fazem o mesmo pela paleta e pela visão **Ajuda e atalhos**;
- `YABook: Escolher sessão de diff` lista sessões anteriores;
- a visão **Alterações do agente**, na barra lateral YABook, lista as sessões pelo
  nome do chat (o renomeado ou o automático do Claude Code; sem ele, o início da
  primeira mensagem) e, em cada uma, **Sessão inteira** e as rodadas com horário
  e o início da mensagem; clicar em um arquivo abre o diff só dele.

## Explicação dos blocos

Com `$yabook diff explain [arquivo]`, o agente escreve uma explicação curta
para cada bloco do diff. A extensão mostra cada explicação como comentário
ancorado no bloco, no diff e no editor comum. `YABook: Navegar pelas
explicações do diff` lista os blocos e abre cada um; `YABook: Ocultar
explicações do diff` remove os comentários da tela. Se o arquivo mudar depois
da explicação, o comentário avisa que a posição pode ter se deslocado.

A cópia anterior mantém a extensão do arquivo, então o VS Code aplica a mesma
linguagem e encoding (por exemplo, fontes ABL em ISO-8859-1).

## Comandos

A visão **Comandos** lista os comandos do YABook lidos da ajuda da versão
instalada, agrupados como no `$yabook help`. Clicar em um comando abre uma aba
com a página dele (o que faz, quando usar, se altera algo, sintaxe, exemplos e
relacionados), que vem do próprio plugin em `references/help/comandos/`. O
ícone ao lado do comando copia `$yabook <comando>`, e `YABook: Explicar um
comando do YABook` procura qualquer comando pela paleta.

## Ajuda e atalhos

A visão **Ajuda e atalhos** abre:

- o site do YABook Tasks (`task board --serve`, porta `tasks.port` ou 8765);
- o mapa de memória (`memory map --serve`, porta 8766 por padrão);
- a ajuda completa (`help.md`) em pré-visualização.

Se o servidor não estiver rodando, a extensão o inicia em um terminal próprio
(fechar o terminal encerra) e abre o navegador quando ele responder. O terminal
roda na pasta pessoal, fora do plugin, para não impedir o sync de trocá-lo. Os scripts
são localizados por `yabook.scriptsDir` ou, sem ela, pela sessão de diff mais
recente, pelo plugin do Claude ou pela cópia mais nova em
`~/.local/share/yabook/plugins`.

## Tema YA LABS

A extensão traz os temas **YA LABS Escuro** e **YA LABS Claro**
(`Preferences: Color Theme`), com o azul escuro da marca nas superfícies. O
realce de sintaxe e o contraste seguem o Night Owl sem itálico (Light Owl na
variante clara): base fria em tons pastel (azul, turquesa, verde-claro e roxo) e
acentos quentes suaves em strings e números. O laranja da marca, suavizado,
aparece só onde o Night Owl usa o roxo de destaque: botões, contadores e a marca
da aba e da visão ativas. Os arquivos em
`themes/` são gerados por `python3 apps/vscode/scripts/themes.py`; edite a
paleta no script, não o JSON.

## Instalação

Cada versão é publicada nas [releases do YABook](https://github.com/ya-labs/YABook/releases)
com a tag `vscode-v<versão>` e o `.vsix` anexado. Para instalar a partir da release:

```bash
gh release download vscode-v<versão> -R ya-labs/YABook -p 'yabook-*.vsix'
code --install-extension yabook-<versão>.vsix
```

Ou baixe o `.vsix` pela página da release e use **Extensões → ... → Install from
VSIX**. A partir do checkout, sem release:

```bash
code --install-extension "$(npm run -s vscode:package)"
```

Depois, recarregue a janela (`Developer: Reload Window`). Atualizar é instalar a
versão nova do mesmo jeito.

## Publicar uma versão

Suba `version` em `apps/vscode/package.json` no PR da mudança. Depois do merge,
na `main` atualizada e sem alterações locais:

```bash
npm run vscode:release -- --notas <arquivo-com-o-que-mudou.md>
```

O script recusa commit fora da `origin/main` e tag já publicada; `--dry-run`
mostra a tag, o título e o corpo sem publicar.

## Configuração

- `yabook.syncAutomatico`: autoriza nesta máquina a sincronização inicial e
  periódica de memória, tarefas, plugin e extensão; desativada até ser habilitada.
  A rotina pode publicar alterações e instalar atualizações de código.
- `yabook.syncIntervaloMinutos`: intervalo em minutos enquanto o VS Code estiver
  aberto; padrão de 15 minutos. Recarregue a janela após alterar.
- `yabook.syncScriptsDir`: scripts confiáveis para sincronização; vazio usa a
  instalação gerenciada. A sincronização não usa caminhos de sessões de diff.
- `yabook.syncVSCodeProfile`: a checagem de versão funciona no perfil atual.
  Para autorizar a instalação automática, confirme `padrao` se estiver usando
  o perfil padrão do VS Code.
- `yabook.diffsDir`: pasta das sessões; vazio usa `YABOOK_DIFFS` ou
  `~/.config/yabook/diffs`;
- `yabook.scriptsDir`, `yabook.python`, `yabook.tasksPort` e
  `yabook.memoryMapPort`: localização do YABook e portas dos atalhos.

Com a sincronização automática habilitada, os atalhos de memória e Tasks aguardam
a sincronização inicial. Em falha ou revisão pendente, é possível tentar de novo
ou continuar offline; a rotina periódica continua tentando. O ícone na barra de
status apresenta o resultado por componente. Propostas e conflitos não são
aprovados automaticamente. A espera vale para os atalhos e edições oferecidos
pela extensão; não bloqueia a CLI nem um quadro já aberto no navegador.

O plugin é atualizado a partir de um commit da `main` oficial, sem usar o
checkout local. O VSIX vem de release estável com SHA-256; antes de substituir a
extensão, o instalador confere compatibilidade e preserva uma cópia recuperável
que corresponde à instalação atual. Se não puder confirmar esses requisitos,
informa a pendência. Após atualizar, recarregue o VS Code e abra nova sessão do
agente para carregar os componentes novos.

## Desenvolvimento

JavaScript sem dependências nem build. Testes da lógica: `npm run vscode:test`.

A visão **Memória** abre os resultados em um painel de leitura, incluindo
conteúdo, detalhes do registro e **Tarefas de origem** quando houver vínculo.
Em **Tarefa ativa**, clique em uma memória relacionada para abrir o mesmo
registro. Use **Vincular memória** no card do quadro para manter os vínculos.
