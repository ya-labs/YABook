# Instalação só da memória do YABook

O plugin `yabook-memoria` traz só a memória: consultar, aprender, revisar e sincronizar a base.
Não traz o método, o Tasks, os comandos `$yabook` nem regras de Git. Funciona no Claude Code.
Para o pacote completo, veja a [instalação do plugin YABook](instalacao-plugin-yabook.md).

## Requisitos

- Claude Code com plugins.
- Python 3.10 ou superior, Git e GitHub CLI (`gh`) autenticado.
- Linux ou macOS. No Windows a instalação ainda não foi homologada.

## Instalar

```bash
claude plugin marketplace add ya-labs/YABook#plugins
claude plugin install yabook-memoria@ya-labs
```

Abra uma sessão nova. A skill aparece como `memoria` e o plugin registra dois hooks:

| Evento | O que faz |
|---|---|
| Início da sessão | Aviso curto, até 400 tokens: quantos registros a base tem para o projeto, os assuntos e como buscar |
| Fim de cada resposta | Agenda em segundo plano o envio do que foi gravado; não escreve nada na conversa |

Não há busca a cada mensagem: o agente consulta a base quando precisa. Falha do hook nunca
interrompe a sessão.

## Primeiro uso

O plugin usa a mesma configuração e a mesma base do YABook completo
(`~/.config/yabook/config.json` e `memory_root`), sem conversão.

- **Já tem base em outra máquina:** clone o repositório privado da base e configure
  `memory_root`, `repository` e `projects`.
- **Base nova:** peça ao agente para iniciar a memória. Ele apresenta o plano (conta, repositório
  privado, pasta e registros) e só aplica com a sua aprovação.

Em `projects`, associe a raiz Git de cada projeto ao seu escopo, por exemplo
`"/home/voce/projetos/app": ["Organização", "App"]`. Sem isso, o aviso mostra só o escopo `Pessoa`.
Detalhes da base em [memória do YABook](memoria-yabook.md).

## Usar

Peça em linguagem natural: "o que a memória sabe sobre o envio pendente?", "grave o que
descobrimos", "revise as propostas da memória", "sincronize a memória". O agente roda os serviços
da skill e mostra o resultado.

## Atualizar

```bash
claude plugin marketplace update ya-labs
claude plugin update yabook-memoria@ya-labs
```

Abra uma sessão nova. A versão é a mesma do plugin `yabook`, publicada junto.

## Remover

```bash
claude plugin uninstall yabook-memoria@ya-labs
```

A base, a configuração e o repositório privado continuam onde estão.

## Junto com o plugin yabook

Com o `yabook` habilitado, o hook do `yabook-memoria` fica em silêncio e não grava nada: o
`yabook` já carrega a memória e faz o envio, e nada sai em dobro. A skill `memoria` continua
disponível.

O hook decide pelas configurações do Claude Code: `enabledPlugins` em `settings.json` do usuário
(`~/.claude`, ou `CLAUDE_CONFIG_DIR`), do projeto (`.claude/settings.json`) e local
(`.claude/settings.local.json`), nessa ordem de precedência, para `yabook` de qualquer
marketplace. Plugin carregado só por `--plugin-dir` não aparece nessas configurações.

Para deixar só a memória, desabilite ou remova o `yabook`:

```bash
claude plugin disable yabook@ya-labs
```
