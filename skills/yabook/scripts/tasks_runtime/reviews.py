"""Revisões do YABook (`plan retro`) guardadas no repositório do Tasks, para a tela Análises.

Cada revisão tem o documento `revisoes/AAAA-MM-DD-retro.md`, o mesmo registrado no Handbook, e o
registro `revisoes/AAAA-MM-DD-retro.json`: data, cobertura, máquinas, agente, como foi feita, as
entregas avaliadas com as issues de cada uma e as propostas. As issues viram links para os cards.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from repo_identity import ADDRESSES, identity

from .store import atomic_write

NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-retro$")
REF = re.compile(r"^[\w.-]+/[\w.-]+#\d+$")
GRADES = ("funciona", "parcial", "sem efeito", "não funciona", "sem dados")
# Gatilho da próxima retro: por entregas, com piso de dias para o efeito ter uso a medir (#701).
# Ajuste em `tasks.retro` da configuração da máquina.
TRIGGER = dict(entregas=50, dias=3, repo=ADDRESSES[0])


def _folder(store):
    return Path(store.root) / "revisoes"


def validate(meta):
    """Registro mínimo para a tela; texto livre fica no documento."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(meta.get("data") or "")):
        raise ValueError("Registro da revisão precisa de data AAAA-MM-DD")
    coverage = meta.get("cobertura") or {}
    if not all(isinstance(coverage.get(key), int) for key in ("de_pr", "ate_pr")):
        raise ValueError("Cobertura precisa de de_pr e ate_pr numéricos")
    for item in meta.get("avaliadas") or []:
        if not item.get("entrega") or item.get("avaliacao") not in GRADES:
            raise ValueError("Entrega avaliada precisa de nome e avaliação entre: " + ", ".join(GRADES))
        if any(not REF.match(ref) for ref in item.get("issues") or []):
            raise ValueError("Issue avaliada precisa do formato dono/repo#N")
    for item in meta.get("propostas") or []:
        if not item.get("titulo") or (item.get("issue") and not REF.match(item["issue"])):
            raise ValueError("Proposta precisa de título e, se houver, issue dono/repo#N")
    return meta


def _closing_issues(ref):
    """Issues fechadas por `ref` quando ele é um PR; None quando é issue ou a consulta falha."""
    import subprocess
    owner, rest = ref.split("/", 1)
    repo, number = rest.split("#")
    query = ('{repository(owner:"%s",name:"%s"){issueOrPullRequest(number:%s){__typename '
             '... on PullRequest{closingIssuesReferences(first:5){nodes{number}}}}}}' % (owner, repo, number))
    try:
        out = subprocess.run(["gh", "api", "graphql", "-f", "query=" + query], capture_output=True, text=True,
                             encoding="utf-8", timeout=30, check=True).stdout
        node = json.loads(out)["data"]["repository"]["issueOrPullRequest"]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None
    if not node or node.get("__typename") != "PullRequest":
        return None
    return ["%s/%s#%d" % (owner, repo, item["number"]) for item in node["closingIssuesReferences"]["nodes"]]


def resolve(meta, store, lookup=_closing_issues):
    """Troca PR pela issue que ele fechou e lista o que continua sem card: o registro liga issues a cards."""
    cards, changed, missing = _cards(store), [], []

    def fix(ref):
        if identity(ref) in cards:
            return [ref]
        issues = lookup(ref)
        if issues:
            changed.append("%s → %s" % (ref, ", ".join(issues)))
            return issues
        return [ref]

    for item in meta.get("avaliadas") or []:
        item["issues"] = list(dict.fromkeys(new for ref in item.get("issues") or [] for new in fix(ref)))
        missing += [ref for ref in item["issues"] if identity(ref) not in cards]
    for item in meta.get("propostas") or []:
        if item.get("issue"):
            found = fix(item["issue"])
            item["issue"] = found[0]
            missing += [ref for ref in found[:1] if identity(ref) not in cards]
    return changed, sorted(set(missing))


def save(store, document, record, lookup=_closing_issues):
    """Grava documento e registro da revisão; a mesma data substitui a versão anterior (o Git guarda o histórico).

    PRs citados como issue viram as issues que fecharam; referências que seguem sem card voltam como aviso.
    """
    meta = validate(json.loads(Path(record).read_text(encoding="utf-8")))
    changed, missing = resolve(meta, store, lookup)
    text = Path(document).read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError("Documento da revisão vazio")
    name = meta["data"] + "-retro"
    folder = _folder(store)
    folder.mkdir(parents=True, exist_ok=True)
    with store.lock():
        atomic_write(folder / (name + ".md"), text if text.endswith("\n") else text + "\n")
        atomic_write(folder / (name + ".json"), json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    result = dict(revisao=name, avaliadas=len(meta.get("avaliadas") or []), propostas=len(meta.get("propostas") or []))
    if changed:
        result["prs_trocados"] = changed
    if missing:
        result["aviso"] = ("Sem card no Tasks: %s. Confira se são issues (não PRs) e se têm tarefa vinculada."
                           % ", ".join(missing))
    return result


def _cards(store):
    """Issue → card do Tasks (id, número, título e coluna), pelo vínculo da tarefa."""
    cards = {}
    for item in store.list():
        task = item["data"]
        for ref in task.get("issue") or []:
            if task.get("nivel") != "epico":
                cards.setdefault(identity(ref), dict(id=task["id"], numero=task.get("numero"),
                                                        titulo=task.get("titulo"), coluna=task.get("coluna")))
    return cards


def _meta(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def listing(store):
    """Revisões da mais recente para a mais antiga, só com o resumo de cada uma."""
    rows = []
    for path in sorted(_folder(store).glob("*-retro.json"), reverse=True):
        meta = _meta(path)
        if meta and NAME.match(path.stem):
            grades = {}
            for item in meta.get("avaliadas") or []:
                grades[item["avaliacao"]] = grades.get(item["avaliacao"], 0) + 1
            rows.append(dict(nome=path.stem, data=meta.get("data"), cobertura=meta.get("cobertura"),
                             como_foi=meta.get("como_foi"), avaliacoes=grades,
                             propostas=len(meta.get("propostas") or [])))
    return dict(revisoes=rows)


def trigger(store, cfg=None, today=None):
    """PRs integrados depois da cobertura da última revisão e dias desde ela, contra os limites do gatilho.

    Lê o retrato `metricas/fluxo.json`, atualizado no início da sessão e no `metricas --atualizar`."""
    limits = dict(TRIGGER, **((cfg or {}).get("retro") or {}))
    last = next(iter(listing(store)["revisoes"]), None)
    if not last:
        return None
    from . import flow
    snapshot = flow.repositories(flow.load(store.root)).get(identity(limits["repo"])) or {}
    after = (last.get("cobertura") or {}).get("ate_pr", 0)
    non_delivery = flow.non_delivery_issues(store)
    delivered = sum(1 for row in snapshot.get("prs", []) if row["numero"] > after
                    and not (row.get("issues") and all(identity(ref) in non_delivery for ref in row["issues"])))
    days = ((today or date.today()) - date.fromisoformat(last["data"])).days
    return dict(ultima=last["nome"], entregas=delivered, dias=days, minimo_entregas=int(limits["entregas"]),
                minimo_dias=int(limits["dias"]), repo=limits["repo"], atualizado=snapshot.get("consultado"),
                pronta=delivered >= int(limits["entregas"]) and days >= int(limits["dias"]))


def trigger_line(state):
    """Uma linha para o painel."""
    return ("%d entregas e %d dias desde a retro %s (gatilho: %d entregas e %d dias)%s."
            % (state["entregas"], state["dias"], state["ultima"][:10], state["minimo_entregas"], state["minimo_dias"],
               "; retro pronta para rodar" if state["pronta"] else ""))


def detail(store, name):
    """Documento e registro de uma revisão, com o card de cada issue citada quando ele existe."""
    if not NAME.match(name or ""):
        raise ValueError("Revisão inválida: " + str(name))
    folder = _folder(store)
    meta = _meta(folder / (name + ".json"))
    if meta is None:
        raise KeyError("Revisão não encontrada: " + name)
    cards = _cards(store)
    card = lambda ref: dict(issue=ref, tarefa=cards.get(identity(ref)))
    avaliadas = [dict(item, issues=[card(ref) for ref in item.get("issues") or []]) for item in meta.get("avaliadas") or []]
    propostas = [dict(item, tarefa=cards.get(identity(item["issue"])) if item.get("issue") else None)
                 for item in meta.get("propostas") or []]
    try:
        document = (folder / (name + ".md")).read_text(encoding="utf-8")
    except OSError:
        document = ""
    return dict(nome=name, registro=dict(meta, avaliadas=avaliadas, propostas=propostas), documento=document)
