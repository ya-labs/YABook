# Revisões do YABook

Registros do `$yabook plan retro`: o que as métricas mostram sobre cada melhoria
entregue e as alternativas propostas ao que não funcionou. Cada revisão começa
da marca de cobertura da anterior. Rota e passos na
[referência da skill](../../skills/yabook/references/planejamento/retro.md).

## Marca inicial

PR #511, integrado em 11/12/2026. A primeira revisão avalia as entregas
integradas depois dele, com cerca de 2 semanas de métricas.

## Modelo

Arquivo `AAAA-MM-DD-retro.md`:

```markdown
# Revisão de DD/MM/AAAA

Cobertura: do PR #<anterior> (DD/MM) ao PR #<último> (DD/MM). Métricas de N dias
das máquinas <lista>.

## Melhorias avaliadas

| Entrega | Efeito pretendido | Observado | Avaliação |
|---|---|---|---|
| #<issue> título curto | o que devia mudar | número do período | funciona, parcial, sem efeito ou sem dados |

## Propostas

- <alternativa>: <por quê>. Como medir: <métrica>.

## Marca de cobertura

PR #<último>, integrado em DD/MM/AAAA.
```
