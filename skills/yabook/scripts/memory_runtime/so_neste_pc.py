"""Projeto marcado como "só neste PC" (#1114): o que é gravado com ele aberto mora numa segunda base, ao lado da principal.

A segunda base não tem Git nem endereço de envio, então nenhum caminho de publicação a alcança. A leitura junta as duas."""
import copy
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from .core import COLLECTIONS, INTERRUPTED, Vault, now, project_scope, read_json, snapshot_entries, write_json
from .file_lock import file_lock

SUFFIX = "-so-neste-pc"
MARK = "marca.json"
GIT_WAIT = 600  # segundos; base grande em PC ocupado leva quase um minuto para refazer o commit
LOCAL = "Gravada só neste PC, porque este projeto está marcado para nunca ser enviado."
HALF = "A separação do projeto que fica só neste PC parou no meio, e nada é enviado até ela terminar. Rode `so-neste-pc --projeto %s` de novo."
WARNING = "Esses registros existem só neste computador: se ele se perder, eles se perdem."


def is_private(vault):
    return vault.root.name.endswith(SUFFIX)


def shared_root(root):
    root = Path(root)
    return root.with_name(root.name[:-len(SUFFIX)]) if root.name.endswith(SUFFIX) else root


def _home(vault):
    return vault.root.with_name(vault.root.name + SUFFIX)


def private(vault):
    """A segunda base, ou None quando nenhum projeto foi marcado neste PC."""
    return None if is_private(vault) or not (_home(vault) / MARK).exists() else Vault(_home(vault))


def _mark(vault):
    other = private(vault)
    return read_json(other.root / MARK) if other else {}  # marca ilegível é erro: na dúvida, nada é gravado nem enviado


def unfinished(vault):
    """Aviso quando a separação parou no meio; o envio não sai enquanto ele existir."""
    mark = _mark(vault)
    return HALF % "/".join(mark["separando"]) if mark.get("separando") else None


def covered(places, scope):
    return isinstance(scope, list) and any(scope[:len(place)] == place for place in places)


def is_open(vault, cfg, workspace):
    """O projeto desta pasta está marcado?"""
    places = _mark(vault).get("projetos")
    if not places:
        return False
    from .errors import repository_root
    return covered(places, project_scope(cfg, repository_root(workspace).as_posix()))


def merge(vault, entries):
    """Junta à leitura os registros da segunda base; no mesmo id, vale o dela, que é o mais novo."""
    other = private(vault)
    if not other:
        return entries
    mine = [dict(entry, so_neste_pc=True) for entry in snapshot_entries(other.valid_snapshot())]
    ids = {entry["id"] for entry in mine}
    return [entry for entry in entries if entry["id"] not in ids] + mine


def records(vault):
    other = private(vault)
    return vault.snapshot()["records"] | (other.snapshot()["records"] if other else {})


def holder(vault, proposal):
    """A base em que a proposta está."""
    other = private(vault)
    return other if other and isinstance(proposal, str) and (other.local / "proposals" / (proposal + ".json")).exists() else vault


def _touches(places, change, *snapshots):
    """A mudança é de um projeto marcado, pelo escopo novo, pelo atual ou por já morar na segunda base (a última)?"""
    if not isinstance(change, dict) or not isinstance(change.get("id"), str) or change.get("collection") not in COLLECTIONS:
        return False
    value, olds = change.get("value"), [snapshot[change["collection"]].get(change["id"]) for snapshot in snapshots]
    return olds[-1] is not None or any(covered(places, entry.get("scope")) for entry in (value, *olds) if isinstance(entry, dict))


def route(vault, cfg, workspace, payload):
    """(base que recebe o lote, lote). Com o projeto marcado aberto, tudo fica neste PC, mesmo o que parece geral."""
    other = private(vault)
    changes = payload.get("changes") if isinstance(payload, dict) else None
    if not other or not isinstance(changes, list):
        return vault, payload
    places, shared, own = _mark(vault).get("projetos", []), vault.snapshot(), other.snapshot()
    if not is_open(vault, cfg, workspace) and not any(_touches(places, change, shared, own) for change in changes):
        return vault, payload
    payload = copy.deepcopy(payload)
    known = {change.get("id") for change in payload["changes"] if isinstance(change, dict) and isinstance(change.get("id"), str)}
    known |= {identifier for collection in COLLECTIONS for identifier in own[collection]}
    outside = {identifier for collection in COLLECTIONS for identifier in shared[collection]} - known
    for change in payload["changes"]:
        if not isinstance(change, dict) or not isinstance(change.get("id"), str):
            continue
        if change.get("collection") == "groups" and change["id"] in shared["groups"] and change["id"] not in own["groups"]:
            raise ValueError("O assunto %s é da parte que é enviada e não muda com um projeto só neste PC. Nada foi gravado: "
                             "tire-o do lote ou crie outro assunto." % change["id"])
        if isinstance(change.get("value"), dict):
            change["value"] = without(change["value"], outside)
        if isinstance(change.get("group"), str) and change["group"] in outside:
            del change["group"]
    return other, payload


def without(value, ids):
    """O registro sem as ligações aos ids indicados."""
    value = copy.deepcopy(value)
    for field in ("members", "entities", "episodes", "learnings"):
        if isinstance(value.get(field), list):
            value[field] = [item for item in value[field] if not isinstance(item, str) or item not in ids]
    if isinstance(value.get("relations"), list):
        value["relations"] = [item for item in value["relations"] if not isinstance(item, dict) or item.get("target") not in ids]
    if isinstance(value.get("parent"), str) and value["parent"] in ids:
        del value["parent"]
    if isinstance(value.get("summary_sources"), dict) and set(value["summary_sources"]) & set(ids):
        value.pop("summary", None)  # o resumo foi escrito com o que saiu
        del value["summary_sources"]
    return value


def refuse(vault, before, changes):
    """Última barreira da base que é enviada: nenhum caminho grava nela o que é de um projeto marcado."""
    other = private(vault)
    if not other or not isinstance(changes, list):
        return []
    if stopped := unfinished(vault):
        return [stopped]
    places, own = _mark(vault).get("projetos", []), other.snapshot()
    return ["changes[%d]: este projeto fica só neste PC, e esta base é enviada. Grave com `lembrar` ou `learn` na pasta do projeto." % index
            for index, change in enumerate(changes)
            if _touches(places, change, before, own) and not (change.get("delete") and change["id"] in before[change["collection"]])]


def listing(vault):
    other, mark = private(vault), _mark(vault)
    if not other:
        return dict(projetos=[], mensagem="Nenhum projeto marcado neste PC.")
    return dict(projetos=["/".join(place) for place in mark["projetos"]], pasta=str(other.root), registros=len(other.snapshot()["records"]),
                aviso=unfinished(vault) or WARNING)


def turn_off(vault, scope):
    """O que já foi gravado continua na segunda base; só o que vier depois volta a ser enviado."""
    with vault.writing():
        mark = _mark(vault)
        if unfinished(vault):
            raise ValueError(unfinished(vault))
        if scope not in mark.get("projetos", []):
            raise ValueError("Este projeto não está marcado: " + "/".join(scope))
        write_json(_home(vault) / MARK, dict(mark, projetos=[place for place in mark["projetos"] if place != scope]))
    return dict(status="unmarked", projeto="/".join(scope), mensagem="As próximas gravações deste projeto voltam a ser enviadas. "
                "As que já estavam só neste PC continuam assim.")


def turn_on(vault, scope):
    """Marca o projeto e tira da base enviada, inclusive do histórico, o que ainda não saiu deste PC."""
    from .gitstore import PUSH_WAIT, clean, git, ready, unfinished_join
    if is_private(vault):
        raise ValueError("Informe em --root a base principal")
    with vault.writing(), vault.lock():
        resuming = _mark(vault).get("separando")
        if resuming and resuming != scope:
            raise ValueError(unfinished(vault))
        if (vault.local / "transaction.json").exists():
            raise ValueError(INTERRUPTED)
        if stopped := unfinished_join(vault):
            raise ValueError(stopped)
        versioned = (vault.root / ".git").exists()
        if versioned and not git(vault.root, "branch", "--show-current").stdout.strip():
            raise ValueError("A base não está numa branch: rode `git switch main` em %s e repita" % vault.root)
        if not resuming:
            ready(vault)
            clean(vault)
        vault.validate(vault.snapshot())
        other = Vault(_home(vault))
        if not (other.root / MARK).exists():
            other.bootstrap(read_json(vault.root / "memory.json")["owner"])
        mark = read_json(other.root / MARK) if (other.root / MARK).exists() else dict(projetos=[])
        if scope in mark["projetos"] and not resuming:
            return dict(status="unchanged", **listing(vault))
        mark = dict(mark, projetos=[place for place in mark["projetos"] if place != scope] + [scope], separando=scope)
        # A marca vem antes de tudo: se o programa parar aqui, nada mais é enviado até o comando ser repetido.
        write_json(other.root / MARK, mark)
        with (vault.local / "push.lock").open("a", encoding="utf-8") as stream, file_lock(stream, timeout=PUSH_WAIT):
            moved, sent = _separate(vault, other, scope, mark, versioned)
        write_json(other.root / MARK, {key: value for key, value in mark.items() if key not in ("separando", "ids")})
    result = dict(status="marked", projeto="/".join(scope), pasta=str(other.root), movidos=moved, aviso=WARNING)
    if sent:
        result["ja_enviados"] = sent
        result["aviso_envio"] = ("%d registro(s) deste projeto já tinham sido enviados antes da marca e continuam no repositório, com o "
                                 "conteúdo da época. O que mudar daqui em diante fica só neste PC." % sent)
    return result


def _separate(vault, other, scope, mark, versioned):
    from .gitstore import _ref, git, has_remote, own_files, related
    from .views import write_views
    branch = git(vault.root, "branch", "--show-current").stdout.strip() if versioned else ""
    base = _ref(vault.root / ".git", "refs/remotes/origin/" + branch) if versioned else ""
    if base and not related(vault, base):
        base = ""
    sent = set(git(vault.root, "-c", "core.quotepath=off", "ls-tree", "-r", "--name-only", base).stdout.splitlines()) if base else set()

    def published(path):
        return json.loads(git(vault.root, "show", base + ":" + path).stdout)

    snapshot, places = vault.snapshot(), [scope]
    paths = [path for path in sorted((vault.root / "history").glob("*.json")) if "history/" + path.name not in sent]
    receipts = dict(zip(paths, _each(read_json, paths)))
    ids, mine, already = set(mark.get("ids", [])), [], 0
    for collection in COLLECTIONS:
        for identifier, entry in snapshot[collection].items():
            if covered(places, entry.get("scope")):
                path = "%s/%s.json" % (collection, identifier)
                already += collection == "records" and path in sent
                if path not in sent:
                    ids.add(identifier)
                    mine.append((collection, entry, None))
                elif (old := published(path)) != entry:
                    mine.append((collection, entry, old))
    def project_change(change):
        return any(covered(places, (change.get(side) or {}).get("scope")) for side in ("before", "after"))
    for receipt in receipts.values():  # também o que já foi apagado ou mudou de projeto sem nunca ter sido enviado
        ids |= {change["id"] for change in receipt["changes"] if project_change(change)
                and "%s/%s.json" % (change["collection"], change["id"]) not in sent}
    # Registro que saiu do projeto antes da marca é de quem o recebeu: fica, sem as versões da época do projeto.
    ids -= {i for c in COLLECTIONS for i, entry in snapshot[c].items() if not covered(places, entry.get("scope"))}
    write_json(other.root / MARK, dict(mark, ids=sorted(ids)))

    # Primeiro a cópia; só depois a retirada. Repetir depois de uma parada chega ao mesmo resultado.
    private_ids = {entry["id"] for _, entry, _ in mine} | {i for c in COLLECTIONS for i in other.snapshot()[c]}
    outside = {i for c in COLLECTIONS for i in snapshot[c]} - private_ids
    _each(lambda item: write_json(other.path(item[0], item[1]["id"]), without(item[1], outside)), mine)
    write_json(other.root / "memory.json", dict(read_json(other.root / "memory.json"), schema_version=snapshot["metadata"]["schema_version"]))
    pattern = _pattern(ids)
    def mentions(value):
        return bool(pattern.search(json.dumps(value, ensure_ascii=False)))
    hidden = [path for path, receipt in receipts.items() if any(map(project_change, receipt["changes"])) or mentions(receipt)]
    _each(lambda path: write_json(other.root / "history" / path.name, receipts[path]), hidden)
    other.validate(other.snapshot())
    write_views(other, other.snapshot())
    if versioned:
        head = git(vault.root, "rev-parse", "HEAD").stdout.strip()
        if head != base and not mark.get("guardado"):  # as versões antigas ficam aqui, num arquivo que o Git sabe abrir
            git(vault.root, "bundle", "create", str(other.root / ("versoes-ate-%s.bundle" % now()[:19].replace(":", ""))), "HEAD", timeout=GIT_WAIT)
            mark["guardado"] = True
            write_json(other.root / MARK, dict(mark, ids=sorted(ids)))

    for collection, entry, old in mine:
        path = vault.path(collection, entry["id"])
        write_json(path, old) if old else path.unlink(missing_ok=True)
    for path in hidden:
        path.unlink(missing_ok=True)
    for collection in COLLECTIONS:
        for identifier, entry in vault.snapshot()[collection].items():
            if (cleaned := _erased(without(entry, ids), pattern)) != entry:
                write_json(vault.path(collection, identifier), cleaned)
    metadata = read_json(vault.root / "memory.json")
    ledger = metadata.get("source_sync", {}).get("entries", {})
    leaving = [key for key, value in ledger.items() if value.get("target") in ids]
    if leaving or mentions(metadata):
        for key in leaving:
            del ledger[key]
        write_json(vault.root / "memory.json", _erased(metadata, pattern))
    cases = vault.root / "avaliacao/casos.json"
    if cases.exists() and (rows := read_json(cases)) != (kept := [row for row in rows if not (
            mentions(row) or ids & {*row.get("esperados", []), *row.get("proibidos", [])})]):
        write_json(cases, kept)
    vault.validate(vault.snapshot())
    write_views(vault, vault.snapshot())
    for name in own_files(vault.root)[0]:
        if name not in sent and pattern.search((vault.root / name).read_text(encoding="utf-8")):
            raise ValueError("Ainda há citação ao projeto em %s; nada será enviado até isso ser resolvido" % name)
    if versioned:
        _commit(vault, branch, base)
        (vault.local / "publication.json").unlink(missing_ok=True)
        head = git(vault.root, "rev-parse", "HEAD").stdout.strip()
        if head != base and has_remote(vault):
            write_json(vault.local / "publication.json", dict(paths=[], files={}, message="docs: envia a memória deste PC", commit=head, automatic=True))
    return sum(collection == "records" for collection, _, _ in mine), already


def _pattern(ids):
    """Acha qualquer um dos ids inteiro, sem casar com o começo de outro id. Id curto, como R2, é palavra comum: não diz nada do
    projeto, e trocá-lo estragaria outros textos."""
    ids = [identifier for identifier in ids if len(identifier) >= 8 and "-" in identifier]
    return re.compile(r"(?<![\w-])(?:%s)(?![\w-])" % "|".join(map(re.escape, sorted(ids)))) if ids else re.compile(r"(?!)")


def _each(action, items):
    """Muitos arquivos pequenos: em paralelo, porque cada gravação espera o disco confirmar."""
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(action, items))


def _erased(value, pattern):
    """Citação em texto corrido a um registro que saiu."""
    return json.loads(pattern.sub("registro só neste PC", json.dumps(value, ensure_ascii=False)))


def _commit(vault, branch, base):
    """Refaz num commit só o que ainda não foi enviado: os commits antigos guardavam o conteúdo do projeto."""
    from .gitstore import git, identify
    ref = "refs/heads/" + branch
    git(vault.root, "update-ref", ref, base) if base else git(vault.root, "update-ref", "-d", ref)
    git(vault.root, "add", "-A", timeout=GIT_WAIT)
    if base and not git(vault.root, "diff", "--cached", "--quiet", check=False).returncode:
        return
    message = "docs: separa o que fica só neste PC"
    if git(vault.root, "commit", "-q", "-m", message, check=False, timeout=GIT_WAIT).returncode:
        identify(vault.root)
        git(vault.root, "commit", "-q", "-m", message, timeout=GIT_WAIT)
