# Sincronização do plugin YABook

Use para `$yabook sync [local|remote]` e `$yabook do sync [local|remote]`.
`sync` apenas compara; `do sync` atualiza automaticamente o pacote instalado.
O pacote inclui `.codex-plugin/`, `.claude-plugin/`, `hooks/`, `assets/`,
`output-styles/` e `skills/yabook/`. No Claude, os estilos também vão para
`~/.claude/output-styles/`; arquivo da pessoa com o mesmo nome é preservado.
Uma skill avulsa deixa de ser o destino. `plugin.json` na raiz
(Agent Plugins) faz o Codex ignorar hooks: é recusado na origem e excedente no destino.
Não confunda com `memory sync`, que sincroniza conhecimento.

## Origem

Sem modo explícito, prefira origem local válida; caso indisponível, use remoto.
Local: checkout atual de `YA-LABS/YABook`, `YABOOK_REPO_PATH` ou checkout conhecido.
Valide identidade, versão, manifestos, hooks, skill e arquivos referenciados.
Uma árvore contendo somente a skill é incompatível; não reduza o pacote.

Remote: branch principal de `https://github.com/YA-LABS/YABook`.
`sync remote` consulta árvore e conteúdos pela API, sem clone/fetch, temporários
ou mutações. Em `do sync remote`, baixe o pacote completo para diretório temporário
e valide; não use pull nem altere o checkout local. Se a branch principal ainda
não contiver o plugin, informe origem incompatível.

## Destino e comparação

Identifique o host e a raiz do plugin que forneceu a skill atual. No Codex,
confirme identidade, marketplace, versão e ativação com `codex plugin list --json`.
O cache fica em `$CODEX_HOME/plugins/cache/<marketplace>/yabook/<versão>` ou
`~/.codex/plugins/cache/...`. Não crie esse diretório manualmente.
Ignore somente testes de desenvolvimento, `__pycache__` e `*.pyc`.
Compare bytes, inclusive imagens, scripts e manifestos; em texto (sem byte nulo),
CRLF equivale a LF: o checkout no Windows tem CRLF e o tarball do GitHub, LF.
Reporte alterados, ausentes e excedentes, sem conteúdo de memória ou configuração.

Para uma origem local, execute via RTK; o adaptador é detectado pelo destino:

```sh
python3 <origem>/skills/yabook/scripts/yabook_plugin.py sync --source <origem> --installed <raiz-do-plugin-atual>
```

Relate origem, destino, host, versão, estado e diferenças. Estados: sincronizado,
desatualizado, não instalado, origem indisponível ou validação falhou.
`sync` não modifica arquivos, registros, Git ou configurações.

## Aplicação autorizada

`do sync` repete a comparação e acrescenta `--apply` ao comando acima.
Não exija comandos manuais de instalação após essa aprovação.
Se já estiver sincronizado, encerre sem reinstalar.

O serviço prepara um pacote imutável por hash, valida os arquivos, atualiza
somente a entrada YABook do marketplace pessoal e executa os comandos oficiais
`codex plugin remove` / `codex plugin add`. Valida o cache instalado contra o
pacote completo. Não edite o cache diretamente. Preserve pacote anterior para
recuperação; em falha, restaure a entrada e reinstale a origem anterior, verificando
o resultado. Se a recuperação falhar, reporte explicitamente a pendência.
Após sucesso, mantenha só o pacote ativo e o anterior imediato (no Claude, o
backup `.yabook-sync-*` do último sync); os mais antigos saem, e os que não
puderem ser apagados aparecem em `prune_failed` sem desfazer o sync.

Preserve outros plugins, memória nativa, repositório de memórias e configurações
do YABook. Plugin desativado ou instalação externa não gerenciada exige resolver
a incompatibilidade antes de atualizar. Não remova a antiga skill avulsa sem
pedido específico. Não faça commit, push, merge, pull nem troque branches.

O adaptador `claude` gerencia o marketplace local `yabook-local` em
`~/.local/share/yabook/claude-marketplace` (instalado em `plugins/yabook`): compara,
substitui o pacote com recuperação, adota instalação manual válida e registra ou
atualiza pelos comandos `claude plugin` (binário no PATH ou da extensão do VS Code).
Com Codex e Claude instalados, `do sync` atualiza os dois destinos; para Kilo,
use `--adapter kilo` explicitamente com o diretório de plugins do Kilo.
No Claude, passe esse caminho em `--installed`, nunca `~/.claude/plugins/cache`:
o `--apply` recusa o cache. Depois de aplicar, o adaptador confere a pasta que o
Claude informa carregar (`active`). `registration` iniciado por `pending` é sync
incompleto: informe o motivo e o comando indicado, sem declarar sucesso.

O adaptador `codex` usa o instalador do Codex. O adaptador `directory` funciona
com qualquer agente que consiga carregar o pacote de um diretório próprio:
instale com `yabook_plugin.py install --source <origem> --output <destino-novo>`
e atualize com `sync --source <origem> --installed <destino> --adapter directory --apply`.
Ele valida, substitui somente a instalação marcada como gerenciada e mantém
backup externo ao pacote. Nunca use esse adaptador para sobrescrever caches
de marketplaces ou pastas de outros plugins. O agente deve confirmar como
carregar o diretório; instalar arquivos não registra hooks no host.
Sem adaptador nativo, prefira o diretório gerenciado e informe requisitos
de carregamento/reinício do host. Não invente comandos de instalação.

O adaptador `kilo` instala um plugin local de JS no diretório global de plugins
do Kilo (`~/.config/kilo/plugin`). Use `--source <pacote-YABook>` e
`--installed <diretório-de-plugins-do-Kilo> --adapter kilo`; o marcador
`.yabook-kilo.json` registra a origem, o hook e o fingerprint, e o plugin gerado
aponta para eles. Ele só altera o plugin do Kilo, com backup/rollback; não
atualiza o pacote usado por Codex/Claude. A prévia não escreve; `--apply`
atualiza e exige nova sessão. Um plugin independente sem marcador não é
substituído.

Após sucesso, informe versão/hash e necessidade de abrir nova sessão para usar
os hooks atualizados. A sessão atual mantém instruções já carregadas. Se o
resultado do adaptador Codex tiver `hook_review_notice`, mostre esse aviso após
a atualização: ela pode exigir nova revisão; indique Configurações > Hooks no
Desktop ou `/hooks` no CLI. Não afirme que a revisão está pendente nem altere a
confiança. Esse campo só aparece após uma atualização efetiva do Codex; não
apresente o aviso em prévias, syncs sem mudanças ou outros hosts.
Esta operação atualiza a instalação somente após `do sync`; `bypass` não o substitui.
