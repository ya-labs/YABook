"""Documento geral de um anexo confidencial: cópia com tarjas no lugar das informações críticas.

O original fica só na base confidencial de uma máquina. O documento geral fica no card, é versionado
e sincronizado, e acompanha o anexo: o `id` (doc-…) não muda quando o original é renomeado ou alterado.
"""
import hashlib
import json
import re
import secrets
from datetime import datetime
from pathlib import Path

from .precommit_hook import find_terms

FIELD = "documentos_gerais"
# Manter em sincronia com CLASSIFICACOES no site.
CLASSIFICATIONS = {"interna": "Interna", "confidencial": "Confidencial", "restrita": "Restrita"}
MAX_TEXT = 20_000
MAX_OMITTED = 20
MAX_OMITTED_TEXT = 120
EXCERPT = 600  # parte do texto mostrada no `task show` e no `task retomar`
ID = re.compile(r"doc-[0-9a-f]{8}")
ATTACHMENT_ID = re.compile(r"[0-9a-f]{64}")
KEYS = {"id", "anexo", "classificacao", "resumo", "omitidos", "alterado_em"}
LOCAL_PATH = re.compile(
    r"file://|(?<![\w/.:])(?:~/|/(?:home|users|root|mnt|media|usr|var|tmp|opt|srv|etc|run|private|volumes)/)"
    r"|(?<!\w)[a-z]:[\\/]|(?<![\w\\])\\\\[\w.$-]+\\", re.I)
# Dados de formato reconhecível. Nomes, valores e condições dependem da revisão da pessoa na prévia.
CRITICAL = (
    ("e-mail", "[e-mail]", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("CPF ou CNPJ", "[documento]", re.compile(r"(?<!\d)(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})(?!\d)")),
    ("senha ou token", "[senha]", re.compile(r"\b(?:senha|password|token|api[_ -]?key)\b[*_`]*\s*[:=][\s*_`\"']*(?![\[\s*_`\"'])\S{4,}", re.I)),
)


def _omitted(values):
    if not isinstance(values, list) or len(values) > MAX_OMITTED:
        raise ValueError("Informe até %d categorias omitidas, em lista" % MAX_OMITTED)
    result = []
    for value in values:
        text = " ".join(value.split()) if isinstance(value, str) else ""
        if not text or len(text) > MAX_OMITTED_TEXT or "\0" in text:
            raise ValueError("Cada categoria omitida precisa de texto entre 1 e %d caracteres" % MAX_OMITTED_TEXT)
        if text.casefold() not in (item.casefold() for item in result):
            result.append(text)
    return result


def _content(payload):
    """Classificação, resumo e categorias conferidos, sem olhar o original."""
    classification, text = payload.get("classificacao"), payload.get("resumo")
    if classification not in CLASSIFICATIONS:
        raise ValueError("Classificação do documento geral: " + ", ".join(CLASSIFICATIONS))
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or "\0" in text:
        raise ValueError("O texto do documento geral precisa de texto entre 1 e %d caracteres" % MAX_TEXT)
    return dict(classificacao=classification, resumo=text.strip(), omitidos=_omitted(payload.get("omitidos", [])))


def validate(documents):
    """Formato do card. Vínculo com anexo inexistente é aceito: plugin antigo troca o anexo sem levar o documento."""
    from .materials import MAX_ATTACHMENTS, attachment_stamp

    if not isinstance(documents, list) or len(documents) > 2 * MAX_ATTACHMENTS:
        raise ValueError("Lista de documentos gerais inválida ou acima do limite")
    ids, linked = set(), set()
    for item in documents:
        if not isinstance(item, dict) or set(item) != KEYS:
            raise ValueError("Metadados do documento geral inválidos")
        if not isinstance(item["id"], str) or not ID.fullmatch(item["id"]) or item["id"] in ids:
            raise ValueError("Identificador de documento geral inválido ou repetido")
        if not isinstance(item["anexo"], str) or not ATTACHMENT_ID.fullmatch(item["anexo"]) or item["anexo"] in linked:
            raise ValueError("Vínculo do documento geral inválido ou repetido")
        _content(item)
        attachment_stamp(item["alterado_em"])
        ids.add(item["id"])
        linked.add(item["anexo"])


def excerpt(document, reference):
    """Documento com o texto encurtado, para leituras do card que não precisam da cópia inteira."""
    text = document["resumo"]
    if len(text) <= EXCERPT:
        return document
    return dict(document, resumo="%s…\n\n(%d caracteres; texto completo: task documento-geral %s %s)" % (
        text[:EXCERPT].rstrip(), len(text), reference, document["id"]))


def build(store, cfg, payload, attachment, previous=None):
    """Documento pronto para o card, ou erro quando falta tarja em dado que o formato denuncia."""
    from .materials import SAO_PAULO

    if not isinstance(payload, dict):
        raise ValueError("Documento geral inválido")
    if not attachment["local"]:
        raise ValueError("O documento geral é só para anexo confidencial; este já está no repositório de tarefas")
    content = _content(payload)
    joined = "\n".join([content["resumo"], *content["omitidos"]])
    if find_terms(joined, store.terms):
        raise ValueError("Documento geral contém termo confidencial; troque por uma tarja, como [cliente]")
    base = str(Path(cfg["confidential"]).expanduser()) if cfg.get("confidential") else None
    if LOCAL_PATH.search(joined) or (base and base.casefold() in joined.casefold()):
        raise ValueError("Documento geral contém caminho local; troque pela tarja [caminho]")
    for kind, mark, pattern in CRITICAL:
        if found := pattern.search(joined):
            raise ValueError("Documento geral contém %s na linha %d; troque pela tarja %s" % (
                kind, joined.count("\n", 0, found.start()) + 1, mark))
    if previous and previous["anexo"] == attachment["id"] and all(previous[key] == value for key, value in content.items()):
        return previous
    return dict(id=previous["id"] if previous else "doc-" + secrets.token_hex(4), anexo=attachment["id"], **content,
                alterado_em=datetime.now(SAO_PAULO).isoformat(timespec="seconds"))


def listing(store, cfg, task):
    """Documentos gerais com o anexo resolvido nesta máquina; nunca informa o caminho do original."""
    from .materials import available

    data = task["data"]
    items = {item["id"]: item for item in data.get("anexos", [])}
    result = []
    for document in data.get(FIELD, []):
        item = items.get(document["anexo"])
        entry = dict(document, original="sem_vinculo")
        if item:
            entry.update(nome=item["nome"], original="disponivel" if available(store, cfg, data["id"], item) else "indisponivel")
            if item.get("maquina"):
                entry["maquina"] = item["maquina"]
        result.append(entry)
    return result


def markdown(document, name=None):
    """Documento em Markdown, para leitura, prévia e retomada."""
    lines = ["# " + (name or document.get("nome") or "Anexo confidencial"), "",
             "- Classificação: " + CLASSIFICATIONS[document["classificacao"]]]
    if document["omitidos"]:
        lines.append("- Informações restritas ao original: " + "; ".join(document["omitidos"]))
    return "\n".join(lines + ["", document["resumo"]]) + "\n"


def run(tasks, identifier, reference, changes=None, *, remove=False, link=None, apply=False, approval_hash=None, revision=None):
    """Lê, ou prepara e grava, o documento geral de um anexo (chave do anexo ou id doc-…)."""
    store, cfg = tasks.store, tasks.cfg
    task = store.get(identifier)
    data = task["data"]
    if revision is not None and revision != task["revision"]:
        from .store import Conflict
        raise Conflict("Tarefa mudou depois da leitura; recarregue antes de gravar: " + data["id"])
    documents = data.get(FIELD, [])
    current = next((item for item in documents if reference in (item["id"], item["anexo"])), None)
    changes = {key: value for key, value in (changes or {}).items() if value is not None}
    if remove and (changes or link):
        raise ValueError("Use --excluir sozinho")
    if not current and not any(item["id"] == reference for item in data.get("anexos", [])):
        raise KeyError("Anexo ou documento geral inexistente nesta tarefa")
    if not (changes or link or remove):
        if not current:
            return dict(documento=None, aviso="Este anexo ainda não tem documento geral")
        shown = next(item for item in listing(store, cfg, task) if item["id"] == current["id"])
        return dict(documento=shown, texto=markdown(shown))
    if remove:
        if not current:
            raise ValueError("Este anexo não tem documento geral")
        upload = dict(acao="excluir-documento", documento=current["id"])
    else:
        base = {key: current[key] for key in ("classificacao", "resumo", "omitidos")} if current else {}
        payload = dict(base, **changes)
        if link:
            if not current:
                raise ValueError("Para vincular, informe o id do documento geral (doc-…)")
            payload["id"] = current["id"]
        upload = dict(acao="editar", id=link or (current or {}).get("anexo") or reference, documento=payload)
    from . import materials
    fields, _ = materials.prepare(store, cfg, task, [], [upload])
    after = next((item for item in fields[FIELD] if item["anexo"] == upload.get("id")), None)
    plan = dict(tarefa=data["id"], revisao=task["revision"], operacao=upload)
    expected = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    name = next((item["nome"] for item in data.get("anexos", []) if after and item["id"] == after["anexo"]), None)
    preview = dict(tarefa=data["id"], excluir=remove, nome_no_card=name, texto=markdown(after, name) if after else None)
    if not apply:
        return dict(preview, gravado=False, approval_hash=expected,
                    aviso="Nada foi gravado. Este texto e o nome do anexo ficam visíveis em todas as máquinas.")
    if approval_hash != expected:
        raise ValueError("Confira a prévia e aplique com o --approval-hash dela; o card ou o texto mudou")
    result = tasks.update_materials(data["id"], uploads=[upload], expected_revision=task["revision"])
    return dict(preview, gravado=True, revision=result["revision"], documento=after and next(
        item["id"] for item in result[FIELD] if item["anexo"] == after["anexo"]))


def docs_root(settings):
    """`plano.docs` da configuração ou a única pasta YABook-docs-* da casa."""
    if settings.get("docs"):
        found = [Path(settings["docs"]).expanduser()]
    else:
        found = sorted(Path.home().glob("YABook-docs-*"))
    found = [path for path in found if path.is_dir()]
    if len(found) != 1:
        raise ValueError("Informe a pasta do Docs em `plano.docs`, no arquivo de configuração do YABook")
    return found[0]
