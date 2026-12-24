"""Identidade do ranking da memória e resumo da comparação para o PR (#759).

A assinatura muda quando muda o código que escolhe e ordena os registros. O CI a compara com a da main para saber
se o PR toca o ranking, e com a da avaliação para recusar comparação de código que não é o do PR."""
import ast
import hashlib
import json
from pathlib import Path

FILES = ("search.py", "retrieval.py", "authority.py", "importance.py")
CONSTANTS = ("usage.py", ("FLOOR", "LIMIT"))  # piso e limite do hook; o resto do arquivo é medição


def _local(name):
    path = Path(__file__).resolve().parent / name
    return path.read_text(encoding="utf-8") if path.exists() else None


def signature(read=_local):
    """`read(nome)` devolve o texto do arquivo, com fim de linha `\\n`, ou None quando ele não existe."""
    source, names = CONSTANTS
    values = {node.targets[0].id: ast.unparse(node.value) for node in ast.parse(read(source) or "").body
              if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in names}
    data = [[name, read(name)] for name in FILES] + [[name, values.get(name)] for name in names]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def summary(before, after):
    """Só números e assinaturas do código: o PR é público, e perguntas e ids de registros são privados."""
    from .usage import compare
    diff = compare(before, after)
    old, new = (report.get("identidade", {}) for report in (before, after))
    return dict(ranking=dict(antes=old.get("ranking"), depois=new.get("ranking")),
                mesmos_casos=diff["mesmos_casos"], mesma_base=old.get("base") == new.get("base"),
                mesmas_opcoes=all(before.get(name) == after.get(name) for name in ("k", "autoridade")),
                casos=after.get("casos", 0), melhoraram=len(diff["melhoraram"]), pioraram=len(diff["pioraram"]),
                diferenca=diff["geral"], tokens_medios=diff["tokens_medios"], latencia_p95_ms=diff["latencia_p95_ms"])
