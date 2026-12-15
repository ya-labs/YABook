# Revisões do YABook

Registros do `$yabook plan retro`: o que as métricas mostram sobre cada melhoria
entregue e as alternativas propostas ao que não funcionou. Cada revisão começa
da marca de cobertura da anterior. Rota e passos na
[referência da skill](../../skills/yabook/references/planejamento/retro.md).

## Marca inicial

PR #390, de 03/12/2026, início da análise que originou o ciclo de métricas.

## Revisões

- [12/12/2026](2026-12-12-retro.md): do PR #390 ao #560.
- [14/12/2026](2026-12-14-retro.md): do PR #560 ao #742.

## Modelo

Cada revisão tem o registro `AAAA-MM-DD-retro.json`, descrito na referência, que
o Tasks usa para ligar as issues avaliadas aos cards. Arquivo `AAAA-MM-DD-retro.md`:

Rascunhos gerados ficam em `AAAA-MM-DD-retro-rascunho.md`. Eles não são registros
da tela Revisões e não avançam a marca até a validação humana e gravação no
formato final.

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
