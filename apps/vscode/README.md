# YABook para VS Code

Mostra no VS Code o que o YABook registra durante o trabalho do agente. A
extensão lê e altera dados somente pelas CLIs do YABook (`yabook_tasks.py` e
`yabook_memory.py`); regras, hooks e memória continuam no plugin.

## Agora

A visão **Agora**, a primeira da barra lateral, lista as conversas recentes de
Claude e Codex com a tarefa, o estado (trabalhando, precisa de você, aguardando
ou terminou) e a última rodada no tooltip. Cada conversa ocupa a posição da
própria última atividade, da mais recente para a mais antiga, sem agrupar por
agente nem por estado; o ícone mostra o estado. Um turno parado pelo limite de
uso do Claude ou do Codex aparece como aguardando o limite até uma nova
tentativa. Clique para abrir a tarefa no site. Ela lê o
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

Use **YABook: Reiniciar o quadro** na paleta de comandos ou no menu da visão
**Tarefa ativa** para abrir o quadro com o plugin atual. Quando uma sincronização
atualiza o plugin com o quadro no ar, a extensão oferece o reinício.

## Memória

A visão **Memória** busca registros, navega pelo índice agrupado por tipo e abre
o registro selecionado. Também mostra propostas e pendências de revisão,
novidades externas trazidas pela sincronização, histórico recente e o estado
local da base (alterações sem commit e commits não publicados). A extensão não
aprova propostas, conflitos ou exclusões.

## Sincronização, comandos e ajuda

A visão **Sincronização** saiu da barra lateral: sincronizar tudo ou um componente
e configurar o sync ficam na paleta de comandos (`YABook: ...`). O estado do sync
aparece no tooltip da barra de status e só chama atenção em erro ou durante a
sincronização.

As visões **Ajuda e atalhos** (site do YABook Tasks, mapa de memória, ajuda
completa e alterações do agente) e **Comandos** (os comandos do `$yabook`, com a
página de cada um e o ícone que copia `$yabook <comando>`) continuam na barra
lateral, recolhidas por padrão; abra-as quando precisar e feche para ocultar.
Na visão **Ajuda e atalhos**, **Reiniciar o quadro do Tasks** reinicia o servidor
com o plugin instalado.

## Alterações do agente

O hook do YABook guarda a versão de cada arquivo antes da primeira edição do
agente na sessão. A extensão abre essas alterações em uma única aba de diff, com
cada arquivo expansível e recolhível:

- `$yabook diff` no agente abre a última rodada (o que mudou desde a sua última
  mensagem); `$yabook diff sessao`, a sessão inteira;
- `YABook: Ver alterações da última rodada` e `YABook: Ver alterações da última
  sessão` fazem o mesmo pela paleta;
- `YABook: Escolher sessão de diff` lista sessões anteriores;
- a visão **Alterações do agente**, na barra lateral YABook, mostra o número de rodadas por revisar (também na barra de status); o botão de check marca a rodada como revisada e o do topo marca todas, com o estado guardado entre sessões e invalidado se a rodada mudar;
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

## Tema YABook

A extensão traz os temas **YABook Escuro** e **YABook Claro**
(`Preferences: Color Theme`), com o azul escuro da marca nas superfícies. O
realce de sintaxe e o contraste seguem o Night Owl sem itálico (Light Owl na
variante clara): base fria em tons pastel (azul, turquesa, verde-claro e roxo) e
acentos quentes suaves em strings e números. O laranja da marca, suavizado,
aparece só onde o Night Owl usa o roxo de destaque: botões, contadores e a marca
da aba e da visão ativas. Os arquivos em
`themes/` são gerados por `python3 apps/vscode/scripts/themes.py`; edite a
paleta no script, não o JSON.

## Tasks numa aba

**YABook: Abrir o Tasks**, na paleta, no topo das visões **Agora** e **Tarefa
ativa** ou em **Ajuda e atalhos**, abre numa aba a mesma página do navegador. Se
o quadro estiver desligado, ele liga. O navegador continua funcionando em
paralelo, com tema e preferências próprios.

- Fechar a aba libera a memória dela. Escondida atrás de outra, ela continua
  viva, para não perder o texto em edição.
- Com a aba aberta, os atalhos de card da extensão abrem nela.
- Se a aba estiver numa janela separada que não apareceu, como pode acontecer ao
  reiniciar o VS Code, abrir o Tasks oferece **Trazer para cá**.
- O VS Code não mostra as caixas de confirmação da página: um aviso aparece, e
  clicar de novo no mesmo lugar confirma.
- Antes de recarregar com texto não salvo, a extensão pergunta. O X da aba não
  pergunta: salve antes de fechar.
- **YABook: Recarregar o Tasks** (ícone no topo da aba) faz o papel do F5.

## Conversas no painel Agora

Clique na conversa para abrir a sessão no agente. O Codex usa a barra lateral e
o Claude escolhe a superfície da sessão, que pode ser uma aba. Use o menu de
contexto para abrir o card no Tasks.

Os botões do quadro que abrem uma conversa do Claude, como **Responder no chat**,
passam por esta extensão e respeitam `claudeCode.preferredLocation`: `sidebar`
abre na barra lateral. Conversa já aberta em uma aba é mostrada nessa aba.

O **✕** ao passar o mouse remove a conversa do painel, também nos arquivados. Ela
volta com mensagem nova ou, se foi removida durante um turno, quando ele termina.
Para trazer de volta antes disso, use **Restaurar** no fim do painel. Isso vale só
para o painel deste VS Code: a conversa continua no agente e no Tasks.

O painel mostra o número da tarefa e o título da conversa quando o agente
disponibiliza esse título. Se há um épico selecionado, a única filha em andamento
aparece como foco visual só quando a própria conversa já trabalhou nela; sem isso,
aparece o épico. Horas e rodadas continuam associadas ao vínculo explícito da
sessão.

Chats do Claude com subagentes recentes ganham uma seção expansível com a descrição, o modelo,
o estado e o tempo de cada um. Enquanto houver subagente trabalhando, o chat mostra ⟳ no lugar
do ✓; o destaque laranja de conclusão não aberta continua. Os concluídos ficam por duas horas, e
o que parou de gravar por 15 minutos sem terminar aparece como sem atividade. A lista vem do
plugin 0.39.0 ou mais novo.

### Horas sem tarefa e retrospectiva

O chat sem tarefa fica no painel enquanto tiver horas a resolver, com o total e o botão
**Escolher tarefa**. A lista traz a tarefa do próprio chat, as recentes e a busca por texto ou
`@número`. A escolhida recebe todas as horas guardadas do chat, cada uma no seu dia, e passa a
ser a tarefa dele se estiver aberta. **Não contar estas horas** descarta o que está guardado, e o
chat segue sem tarefa. Chats parados antes de hoje ficam na seção recolhida **Dias anteriores**.
As horas são oferecidas por 7 dias.

Quando a retrospectiva está pronta, o aviso no topo copia o comando `$yabook plan retro` para
colar num chat. **Depois** esconde o aviso até o dia seguinte, neste VS Code.

Os dois avisos dependem de uma versão do plugin que envie esses dados; com plugin mais antigo, o
painel funciona sem eles.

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
no commit integrado da `dev`, com a suíte completa aprovada e sem alterações locais:

```bash
npm run vscode:release -- --notas <arquivo-com-o-que-mudou.md>
```

O script recusa commit fora da `origin/dev` ou sem a suíte aprovada, e tag já publicada; `--dry-run`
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
