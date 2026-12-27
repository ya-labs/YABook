# Contratos canônicos de artefatos

Contratos de saída e validação para `issue`, `branch`, `commit` e `pr`.

## Regras gerais

- Retorne apenas os campos definidos, sem análise, justificativa, confiança,
  autorização ou próximos passos no artefato.
- Preserve decisões confirmadas na conversa, na issue, no diff e nas fontes
  aplicáveis. Não invente títulos, labels, caminhos, vínculos ou decisões.
- O diff, não listas em issue ou PR, é a fonte dos arquivos alterados.
- `Size` é sempre um campo do Project; nunca label, título ou conteúdo de
  branch, commit e PR.
- Issue e PR usam texto e bullets documentais, sem checklists ou caixas de
  progresso (`- [ ]`, `- [x]`). Aceite e validação são descritos, sem marcação manual.
- Antes de `do issue`, `do branch`, `do commit` ou `do pr`, valide o artefato
  correspondente. Não corrija conteúdo silenciosamente.
- Em `auto`, valide os mesmos contratos antes de executar artefatos delegados.
  Ajuste pontual sem issue dispensa número e vínculo; não invente `Closes` nem
  branch numerada. Registre a exceção e use nome descritivo se criar branch.
- Em divergência, interrompa antes da mutação e informe `Campo inválido`,
  `Motivo` e `Correção necessária` de forma objetiva.

## Campos por comando

| Comando | Saída permitida |
| --- | --- |
| `issue title` | `Título` |
| `issue desc` | `Corpo` |
| `issue` | `Título`, `Corpo`, `Labels sugeridas` e `Size (Project)` |
| `issue package` | `Título`, `Corpo`, `Labels sugeridas` e `Size (Project)` |
| `branch name` e `branch` | `Nome` |
| `commit message` | `Mensagem` e `Descrição` quando houver corpo |
| `pr title` | `Título` |
| `pr desc` | `Corpo` |
| `pr` | `Título` e `Corpo` |

## Conteúdo de issue e PR

Escreva para o agente que continua o trabalho. O mínimo é este; o formato é livre.

- **Issue:** o que se quer e por quê; o que fica fora; como saber que terminou; fatos e
  decisões confirmados, separados de suposição.
- **PR:** o que mudou e por quê; como foi provado e o que não foi testado; risco, limite
  ou pendência para o próximo agente; a issue que fecha (`Closes #numero`) ou atende.

A primeira frase resume o texto e vira o `Resumo rápido` do card e do relatório no Tasks.
Sem bloco para IA nem repetição; diga o que falta definir. Seção exigida
pelo repositório, como `## Prova real`, continua. Não reescreva texto antigo pela forma.

Não liste arquivos ou histórico. Em pacote, use contexto estável, sem
demandas, pendências ou validações por entrega: estas ficam nos commits e PR.

## Descrição de tarefa

O card criado de uma issue guarda o texto dela. Para card criado direto no Tasks, siga o
[contrato da descrição](../task/contratos.md#contrato-da-descrição).

## Validação antes de ações `do`

Issue ou pacote: aplique a conferência de responsável, Project e tarefa de
`github/issues-projects.md` antes de declarar a criação concluída.

| Ação | Campos e formato obrigatórios |
| --- | --- |
| `do issue` | título objetivo; corpo com o mínimo acima; labels do catálogo confirmado; `Size` de `1` a `5` no Project. |
| `do issue package` | título objetivo; corpo estável com o propósito do pacote, sem lista de demandas; labels oficiais e `Size` de `1` a `5`. `do issue` após prévia de pacote usa este contrato. |
| `do branch` | uma issue inequívoca; nome no formato `numero-descricao-curta`; número igual ao da issue; sem tipo, `#`, acentos ou espaços. |
| `do commit` | assunto `tipo: descrição curta`, com tipo aceito e descrição não vazia; corpo separado por linha em branco, obrigatório para pacotes e ajustes via `bypass`. |
| `do pr` | título objetivo, sem prefixo de tipo; corpo com o mínimo acima e `Closes #numero`; número vinculado à issue confirmada. Aplique também ao atualizar um PR. |

## Cenários de contrato

| Artefato | Aceitar | Rejeitar |
| --- | --- | --- |
| Issue | título, corpo, labels canônicas e `Size` no Project; corpo com o mínimo, em qualquer formato. | `Size` em label ou título, label não confirmada, mínimo incompleto ou suposição como fato. |
| Branch | `92-reforcar-contratos` para a issue `#92`. | número diferente da issue, `docs/92-contratos`, `#92 contratos` ou nome com acentos/espaços. |
| Commit | assunto válido, com corpo documentado quando aplicável. | assunto sem tipo ou descrição; corpo obrigatório ausente ou conteúdo não confirmado. |
| PR | `Acompanhar perguntas por destinatário`, com vínculo confirmado e o mínimo no corpo. | título com prefixo de tipo, como `feat:`, `fix:` ou `feat(tasks):`; `Closes` ausente ou divergente, mínimo incompleto, listagem de arquivos ou decisão/vínculo inventado. |

Pacotes usam `issue-package.md`: valide propósito geral e descrição estável,
sem exigir `Escopo`, critérios por demanda, limites ou encerramento preenchidos.
Não copie o documento recebido nem acrescente pendências à issue. O PR resume
commits documentados contra a base, confere o diff final e usa merge commit.
O merge encerra o pacote. Issues e PRs com checklists de progresso são inválidos.
Nos contratos de branch e PR, as exigências de número e `Closes` aplicam-se ao
fluxo com issue; ajuste pontual autorizado sem issue é exceção explícita.
O ajuste pontual em `auto` também exige corpo documentado, com registro de ajuste
sem issue; não afirme uso de `bypass` se não foi invocado.

Sugestões de commit documentado usam dois blocos de código: `Mensagem` (assunto)
e `Descrição` (corpo). A descrição explica motivo, alteração e exceção quando
aplicável; validações ficam no relatório e no PR. No Git, assunto e corpo formam
um único commit; a separação dos blocos é o formato de apresentação à pessoa.
