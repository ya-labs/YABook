# Aprender

Uma memória: `lembrar`, sem arquivo. Aqui, o lote para várias mudanças, relações e arquivamento.

`learn --input <lote.json> --actor <agente> --workspace <raiz-do-projeto>` grava pela política
local (`learning.mode` da configuração): `automatic` aplica o que passa nas regras; `manual` ou
caso duvidoso vira proposta em `review`.

```json
{
  "assessment": {"verdict": "add", "reason": "por que entra", "utility": "quando ajuda",
                 "application": "o que fazer", "evidence_status": "o que foi verificado"},
  "learning": {"source": "development", "conflicts": []},
  "changes": [{"collection": "records", "id": "kn-app-envio-pendente", "value": {
    "title": "Envio fica pendente quando o token expira", "scope": ["Org", "Projeto"],
    "kind": "knowledge", "state": "confirmed",
    "content": "Sintoma → causa → onde está → como verificar.",
    "application": "Quando aplicar e o que fazer.",
    "triggers": ["envio fica pendente", "fila não sai do aparelho"],
    "keywords": ["nome_tecnico", "tabela"],
    "evidence": [{"type": "code", "ref": "caminho/arquivo:linha", "level": "static"}]}}]
}
```

| Campo | Regra |
|---|---|
| `scope` | o do projeto configurado; outro escopo vira revisão |
| `kind` | `knowledge`, `procedure`, `preference` ou `profile` |
| `triggers` | obrigatório em conhecimento e procedimento: frases como a pessoa descreveria o problema |
| `keywords` | nomes técnicos; tecnologia com versão, para outros projetos acharem |
| `evidence` | obrigatória; relato fora da base leva `summary` de até 400 caracteres |
| `learning.source` | `development` ou `user_statement`; preferência e perfil só com declaração da pessoa, escopo `["Pessoa"]` |
| `learning.conflicts` | conflitos encontrados ao consultar o relacionado; não declare vazio sem consultar |

Para atualizar, use o mesmo `id` com o conteúdo consolidado e `"verdict": "update"`.

| Resposta | O que fazer |
|---|---|
| `memory_updated` | aviso curto: `Memória atualizada: <assunto>` |
| `similar_found` | mesmo assunto: refaça com o ID apontado; outro assunto, depois de ler: `learning.distinct: ["<id>"]` |
| `pending_review` | fica em `review`; explique só se afetar a tarefa. Com `proximo`, rode o que ele diz |
| `publication` `local_only` | salvo só neste PC. Se `situacao` disser que a base deixou de ser enviada, avise a pessoa |
| `publication` `scheduled`, `pending_commit` ou `pending_push` | gravado; o envio sai em segundo plano ou com `publish`. `falha` é o motivo da tentativa anterior |
| **`falha: conflict`** ou **`refused`** | não se resolve sozinho e nada mais é enviado: avise a pessoa e siga o `aviso` |
