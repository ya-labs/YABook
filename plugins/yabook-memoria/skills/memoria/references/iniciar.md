# Iniciar a base

## Só neste PC

`--root <pasta nova> bootstrap --configurar` cria a base com histórico de versões, sem conta, `gh` nem rede.
Para enviar depois: repositório privado vazio, `git remote add origin <endereço>` na base e `publish`.
Para gravar conhecimento de um projeto, na pasta dele: `bootstrap --projeto Org/Projeto`.

O resto desta página trata da base num repositório privado do GitHub da pessoa
(`YABook-memory-<login>`), clonado em `memory_root`. Exige `git` e `gh` autenticado.

## Base que já existe em outra máquina

Clone o repositório privado e grave na configuração (`~/.config/yabook/config.json`):

```json
{"memory_root": "/caminho/da/base", "repository": "LOGIN/YABook-memory-LOGIN",
 "projects": {"/caminho/do/projeto": ["Org", "Projeto"]}, "learning": {"mode": "automatic"}}
```

Mostre a alteração à pessoa antes de gravar.

## Base nova

Sempre com plano apresentado e aprovado pela pessoa; nunca crie uma segunda base para a mesma conta.

1. `migration-start --agent <agente> --source <memória atual ou pasta vazia> --output <checkpoint>`
   e `migration-block --state <checkpoint>` para ler cada bloco inteiro.
2. Monte o lote curado (`assessment` e `changes`, formato de [aprender](aprender.md)) e registre
   as decisões com `migration-checkpoint --state <checkpoint> --input <json>`.
3. `init-plan --agent <agente> --source <origem> --curated <lote> --migration <checkpoint>
   --output <plano>` e apresente conta, repositório, pasta, registros e política.
4. Com a aprovação: `init-apply --plan <plano> --curated <lote> --approval-hash <hash>
   --config <config>`. Cria o repositório privado, publica e grava `memory_root`.

`--root` desses comandos é a pasta da base nova. Detalhes:
`manual/guias/memoria-yabook.md` no repositório do YABook.
