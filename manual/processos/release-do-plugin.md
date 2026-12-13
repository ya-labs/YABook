# Release do plugin YABook

A versão e o changelog do plugin são gerados pelo release-please, só neste
repositório. Outros projetos da YA LABS, como o Sales-Mobile, têm versão própria
e não usam este fluxo.

## Como funciona

1. Cada PR entra por squash com assunto `tipo: descrição (#PR)`.
2. O release-please acompanha a `main` e mantém um PR de release com o
   `CHANGELOG.md` e a nova versão nos manifestos do Claude
   (`.claude-plugin/plugin.json`) e do Codex (`.codex-plugin/plugin.json`).
3. `fix:` sobe o patch; `feat:` sobe o minor; mudança incompatível (`!`) também
   sobe o minor enquanto a versão for `0.x`. `docs:`, `chore:`, `refactor:` e
   `ci:` não geram release nem entram no changelog.
4. Mesclar o PR de release cria a tag e a release no GitHub.

PRs de funcionalidade **não** sobem mais a versão à mão. A extensão do VS Code
tem versão própria e continua pelo `npm run vscode:release`.

## Configuração

- `release-please-config.json` e `.release-please-manifest.json` na raiz.
- `.github/workflows/release-please.yml` roda a cada push na `main`.
- O repositório precisa permitir que o GitHub Actions crie Pull Requests
  (Settings → Actions → General → Workflow permissions).
- PR aberto com o token padrão do Actions não dispara `pull_request`; por isso o
  workflow dispara o `Testes` por `workflow_dispatch` na branch do PR de release,
  que recebe os checks exigidos pela `main`.
- Mudanças só em `apps/vscode` não geram release do plugin.

A validação `claude plugin validate --strict` roda no CI como job informativo: hoje
apenas aponta que `plugin.json` não declara `network.hosts`.
