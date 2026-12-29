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
NOTE = "so-neste-pc.json"
GONE = ("Há projeto marcado como só neste PC, e a pasta da memória dele não está em %s. Por segurança, a memória não lê, não grava nem envia. Devolva a "
        "pasta a esse lugar; se ela se perdeu, rode `so-neste-pc --projeto %s` para começar outra, com o que há na principal")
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
    """A segunda base, ou None quando nenhum projeto foi marcado neste PC. Se ela sumiu, é erro: na dúvida, nada é gravado nem enviado."""
    if is_private(vault):
        return None
    home, note = _home(vault), vault.local / NOTE
    if (home / MARK).exists():
        return Vault(home)
    if note.exists() and (places := read_json(note)["projetos"]):
        raise ValueError(GONE % (home, "/".join(places[0])))
    return None


def _mark(vault):
    other = private(vault)
    return read_json(other.root / MARK) if other else {}


def _save(vault, mark):
    """A marca mora na segunda base; a cópia ao lado da principal só serve para notar que a pasta sumiu."""
    write_json(vault.local / NOTE, dict(projetos=mark["projetos"]))
    write_json(_home(vault) / MARK, mark)


def _entries(other):
    """Leitura da segunda base, dizendo qual arquivo não abre."""
    try:
        return other.valid_snapshot()
    except ValueError as error:
        for path in (path for collection in COLLECTIONS for path in (other.root / collection).glob("*.json")):
            try:
                read_json(path)
            except ValueError:
                raise ValueError("Arquivo ilegível na memória que fica só neste PC: %s. Restaure-o ou tire-o da pasta" % path) from error
        raise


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
    own, shared = _entries(other), vault.snapshot()
    ids = {i for c in COLLECTIONS for i in own[c]}
    hidden = ids | set(_mark(vault).get("apagados", []))
    # Uma leitura só das duas: um assunto do projeto pode ter membros na parte geral.
    both = {c: {**{i: entry for i, entry in shared[c].items() if i not in hidden}, **own[c]} for c in COLLECTIONS}
    return [dict(entry, so_neste_pc=True) if entry["id"] in ids else entry for entry in snapshot_entries(both)]


def linked(snapshot, known=None, before=None):
    """A segunda base como ela é conferida: sem as ligações ao que mora na principal. Com `known`, a ligação nova precisa existir lá;
    a que já estava em `before` passa, porque o conhecimento geral pode ser apagado depois e não pode travar o projeto."""
    here = {i for c in COLLECTIONS for i in snapshot[c]}
    def cited(entry):
        found = [item for field in ("members", "entities", "episodes", "learnings") if isinstance(entry.get(field), list) for item in entry[field]]
        found += [item.get("target") for item in entry.get("relations") or [] if isinstance(item, dict)] if isinstance(entry.get("relations"), list) else []
        found += [entry.get("parent"), entry.get("project_id"), *(entry["summary_sources"] if isinstance(entry.get("summary_sources"), dict) else [])]
        return {item for item in found if isinstance(item, str)} - here
    result = dict(snapshot)
    for collection in COLLECTIONS:
        result[collection] = {}
        for identifier, entry in snapshot[collection].items():
            missing = cited(entry)
            if known is not None:
                missing &= set(known) | cited(before[collection].get(identifier) or {})
            result[collection][identifier] = without(entry, missing) if missing else entry
    return result


def shared_ids(vault):
    """{id: coleção} da base principal, aceitos como ligação na segunda; None quando `vault` é a principal.

    Lido antes da trava da segunda base: a principal, com a dela, espera pela segunda, e as duas ficariam presas."""
    if not is_private(vault):
        return None
    snapshot, gone = Vault(shared_root(vault.root)).snapshot(), read_json(vault.root / MARK).get("apagados", [])
    return {i: c for c in COLLECTIONS for i in snapshot[c] if i not in gone}


def clashes(changes, known):
    """Id único nas duas bases: em outra coleção, um item esconderia o outro na leitura."""
    return ["changes[%d]: %s já é o id de outro item neste PC. Use outro id" % (index, change["id"]) for index, change in enumerate(changes)
            if isinstance(change, dict) and not change.get("delete") and isinstance(change.get("id"), str)
            and known.get(change["id"], change.get("collection")) != change.get("collection")]


def records(vault):
    other, shared = private(vault), vault.snapshot()["records"]
    if not other:
        return shared
    gone = set(_mark(vault).get("apagados", []))
    return {identifier: entry for identifier, entry in shared.items() if identifier not in gone} | _entries(other)["records"]


def deleted(vault, changes):
    """Registro apagado na segunda base não volta pela versão que a principal ainda guarda. Gravar o mesmo id de novo, em qualquer
    das duas, tira o nome da lista."""
    path = (vault.root if is_private(vault) else _home(vault)) / MARK
    if not path.exists():
        return
    mark = read_json(path)
    before = set(mark.get("apagados", []))
    after = before - {c["id"] for c in changes if not c.get("delete")}
    if is_private(vault):
        after |= {c["id"] for c in changes if c.get("delete")}
    if after != before:
        write_json(path, dict(mark, apagados=sorted(after)))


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
    places, shared, own = _mark(vault).get("projetos", []), vault.snapshot(), _entries(other)
    if not is_open(vault, cfg, workspace):
        touching = [_touches(places, change, shared, own) for change in changes]
        if not any(touching):
            return vault, payload
        if not all(touching):
            raise ValueError("O lote mistura um projeto que fica só neste PC com o que é enviado. Nada foi gravado: separe em dois lotes")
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
        if change.get("delete") and change["id"] in outside | {i for c in COLLECTIONS for i in shared[c]} and not any(
                change["id"] in own[c] for c in COLLECTIONS):
            raise ValueError(("%s já foi apagado neste PC" if change["id"] in _mark(vault).get("apagados", []) else
                              "%s é da parte que é enviada: para apagá-lo, rode de outra pasta. Nada foi gravado") % change["id"])
        if isinstance(change.get("value"), dict):
            change["value"].pop("so_neste_pc", None)  # veio do `show`
        if isinstance(change.get("group"), str) and change["group"] in outside:
            del change["group"]  # quem grava é avisado: o assunto geral é enviado e não pode citar o registro
    return other, payload


def without(value, ids):
    """O registro sem as ligações aos ids indicados."""
    value = copy.deepcopy(value)
    for field in ("members", "entities", "episodes", "learnings"):
        if isinstance(value.get(field), list):
            value[field] = [item for item in value[field] if not isinstance(item, str) or item not in ids]
    if isinstance(value.get("relations"), list):
        value["relations"] = [item for item in value["relations"] if not isinstance(item, dict) or item.get("target") not in ids]
    for field in ("parent", "project_id"):
        if isinstance(value.get(field), str) and value[field] in ids:
            del value[field]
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
    places, own = _mark(vault).get("projetos", []), _entries(other)
    pattern = _pattern({i for c in COLLECTIONS for i in own[c]} | set(_mark(vault).get("apagados", [])) - {i for c in COLLECTIONS for i in before[c]})
    if any(isinstance(c, dict) and c.get("collection") == "metadata" and pattern.search(json.dumps(c, ensure_ascii=False)) for c in changes):
        return ["O controle da base cita um registro que fica só neste PC, e esta base é enviada"]
    return ["changes[%d]: este projeto fica só neste PC, e esta base é enviada. Grave com `lembrar` ou `learn` na pasta do projeto." % index
            for index, change in enumerate(changes)
            if _touches(places, change, before, own) and not (change.get("delete") and change["id"] in before[change["collection"]])] + clashes(
                changes, {i: c for c in COLLECTIONS for i in own[c]})


def names_marked(vault, source):
    places = _mark(vault).get("projetos", [])
    listed = [scope for field in ("includes", "excludes") for scope in (source.get(field) or [])] if isinstance(source, dict) else []
    return any(covered(places, scope) for scope in listed if isinstance(scope, list))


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
        _save(vault, dict(mark, projetos=[place for place in mark["projetos"] if place != scope]))
    return dict(status="unmarked", projeto="/".join(scope), mensagem="As próximas gravações deste projeto voltam a ser enviadas. "
                "As que já estavam só neste PC continuam assim.")


def turn_on(vault, scope):
    """Marca o projeto e tira da base enviada, inclusive do histórico, o que ainda não saiu deste PC."""
    from .gitstore import PUSH_WAIT, _record, clean, git, has_remote, lost_remote, ready, unfinished_join
    if is_private(vault):
        raise ValueError("Informe em --root a base principal")
    with vault.writing(), vault.lock():
        other = Vault(_home(vault))
        lost = vault.local / NOTE
        mark = read_json(other.root / MARK) if (other.root / MARK).exists() else dict(projetos=read_json(lost)["projetos"] if lost.exists() else [])
        resuming = mark.get("separando")
        if resuming and resuming != scope:
            raise ValueError(unfinished(vault))
        if (vault.local / "transaction.json").exists() or (other.local / "transaction.json").exists():
            raise ValueError(INTERRUPTED)
        if stopped := unfinished_join(vault):
            raise ValueError(stopped)
        if (other.root / MARK).exists() and scope in mark["projetos"] and not resuming:
            return dict(status="unchanged", **listing(vault))
        base = branch = ""
        if (vault.root / ".git").exists():
            branch = git(vault.root, "branch", "--show-current").stdout.strip()
            if not branch:
                raise ValueError("A base não está numa branch: rode `git switch main` em %s e repita" % vault.root)
            if gone := lost_remote(vault):  # sem o remoto não dá para saber o que já foi enviado
                raise ValueError("Nada foi marcado. " + gone)
            # O que este PC e o remoto têm em comum. O que o outro lado tem a mais continua lá e chega pela junção de sempre.
            base = git(vault.root, "merge-base", "HEAD", "refs/remotes/origin/" + branch, check=False).stdout.strip()
            if not base and has_remote(vault) and _record(vault).get("enviado"):
                raise ValueError("Não sei o que já foi enviado ao repositório: rode `sync` nesta base e repita. Nada foi marcado")
        if not resuming:
            ready(vault)
            clean(vault)
        with (vault.local / "push.lock").open("a", encoding="utf-8") as stream, file_lock(stream, timeout=PUSH_WAIT):
            # Tudo é montado e conferido antes de qualquer arquivo mudar: uma recusa aqui não deixa nada pela metade.
            plan = _plan(vault, other, scope, mark, base)
            if not (other.root / "memory.json").exists():
                other.bootstrap(plan["metadata"]["owner"])
            mark = dict(mark, projetos=[place for place in mark["projetos"] if place != scope] + [scope], separando=scope, ids=sorted(plan["ids"]))
            # A marca vem antes de tudo: se o programa parar aqui, nada mais é enviado até o comando ser repetido.
            _save(vault, mark)
            _separate(vault, other, plan, branch, base, mark)
        _save(vault, {key: value for key, value in mark.items() if key not in ("separando", "ids", "guardado")})
    result = dict(status="marked", projeto="/".join(scope), pasta=str(other.root), movidos=plan["moved"], aviso=WARNING)
    if plan["cut"]:
        result["ligacoes_cortadas"] = plan["cut"]
        result["aviso_ligacoes"] = ("%d item(ns) do conhecimento geral citavam registros deste projeto. A citação saiu deles, porque eles são "
                                    "enviados; assunto que perdeu membro precisa de resumo novo." % plan["cut"])
    if plan["sent"]:
        result["ja_enviados"] = plan["sent"]
        result["aviso_envio"] = ("%d registro(s) deste projeto já tinham sido enviados antes da marca e continuam no repositório, com o "
                                 "conteúdo da época. O que mudar daqui em diante fica só neste PC. Se a base for ligada a outro repositório, "
                                 "o que já tinha sido enviado vai para ele também." % plan["sent"])
    elif _record(vault).get("enviado") and not base:
        result["aviso_envio"] = "Esta base já foi enviada a um repositório que não está mais ligado: o que foi para lá continua lá."
    return result


def _plan(vault, other, scope, mark, base):
    """O conteúdo final das duas bases, sem gravar nada."""
    from .gitstore import git
    def tree(*args):
        return git(vault.root, "-c", "core.quotepath=off", *args).stdout
    sent = set(tree("ls-tree", "-r", "--name-only", base).splitlines()) if base else set()
    changed = set(tree("diff", "--name-only", base).splitlines()) if base else set()
    ids, gone = set(mark.get("ids", [])), set(mark.get("apagados", []))
    # Todos os marcados: se a segunda base se perdeu, ela recomeça com cada um deles.
    snapshot, places = vault.snapshot(), [place for place in mark["projetos"] if place != scope] + [scope]
    metadata = snapshot["metadata"]
    own = other.snapshot() if (other.root / "memory.json").exists() else {c: {} for c in COLLECTIONS}
    paths = [path for path in sorted((vault.root / "history").glob("*.json")) if "history/" + path.name not in sent]
    receipts = dict(zip(paths, _each(read_json, paths)))
    copies, restored, removed, moved, already = {c: {} for c in COLLECTIONS}, [], [], 0, 0
    # A segunda base recebe o projeto inteiro, para os registros dele continuarem ligados entre si.
    for collection in COLLECTIONS:
        for identifier, entry in snapshot[collection].items():
            if not covered(places, entry.get("scope")):
                continue
            path = "%s/%s.json" % (collection, identifier)
            already += collection == "records" and path in sent and covered([scope], entry["scope"])
            if path not in sent:
                removed.append((collection, identifier))
                moved += collection == "records"
            elif path in changed:
                restored.append((collection, identifier, json.loads(tree("show", base + ":" + path))))
                moved += collection == "records"
            if identifier not in own[collection] and identifier not in gone:  # o que a segunda base já tem, ou apagou, é mais novo
                copies[collection][identifier] = entry
    def of_project(change):
        return any(covered(places, (change.get(side) or {}).get("scope")) for side in ("before", "after"))
    ids = ids | {identifier for _, identifier in removed}
    for receipt in receipts.values():  # também o que já foi apagado ou mudou de projeto sem nunca ter sido enviado
        ids |= {change["id"] for change in receipt["changes"] if of_project(change)
                and "%s/%s.json" % (change["collection"], change["id"]) not in sent}
    # Registro que saiu do projeto antes da marca é de quem o recebeu: fica, sem as versões da época do projeto.
    ids -= {i for c in COLLECTIONS for i, entry in snapshot[c].items() if not covered(places, entry.get("scope"))}
    pattern = _pattern(ids)
    def mentions(value):
        return bool(pattern.search(json.dumps(value, ensure_ascii=False)))
    hidden = {path: receipt for path, receipt in receipts.items() if any(map(of_project, receipt["changes"])) or mentions(receipt)}

    ledger = metadata.get("source_sync", {}).get("entries", {})
    private_metadata = {key: value for key, value in metadata.items() if key != "maintenance"}  # a origem dos registros continua a mesma
    final = dict(metadata=private_metadata, **{c: {**own[c], **copies[c]} for c in COLLECTIONS})
    vault.validate(linked(final))

    shared = {c: dict(snapshot[c]) for c in COLLECTIONS}
    for collection, identifier in removed:
        del shared[collection][identifier]
    for collection, identifier, entry in restored:
        shared[collection][identifier] = entry
    cut = sum(without(entry, ids) != entry for c in COLLECTIONS for entry in shared[c].values())
    shared = {c: {i: _erased(without(entry, ids), pattern) for i, entry in values.items()} for c, values in shared.items()}
    if ledger:
        kept = {key: value for key, value in ledger.items() if value.get("target") not in ids}
        metadata = dict(metadata, source_sync=dict(metadata["source_sync"], entries=kept))
    metadata = _erased(metadata, pattern)
    vault.validate(dict(metadata=metadata, **shared))
    writes = [(c, i, entry) for c in COLLECTIONS for i, entry in shared[c].items() if entry != snapshot[c][i]]
    sources = vault.root / "sources.json"
    if sources.exists() and pattern.search(sources.read_text(encoding="utf-8")):
        raise ValueError("sources.json cita um registro do projeto: tire a citação e repita. Nada foi marcado")

    # A pergunta de um caso não diz de que projeto veio: o que ainda não foi enviado fica todo neste PC, e o avaliador lê os dois.
    from .cases import CASES
    cases = read_json(vault.root / CASES) if (vault.root / CASES).exists() else []
    old = json.loads(tree("show", base + ":" + CASES.as_posix())) if CASES.as_posix() in sent else []
    return dict(ids=ids, cut=cut, moved=moved, sent=already, copies=copies, hidden=hidden, private_metadata=private_metadata, metadata=metadata,
                removed=removed, writes=writes, cases=(old, [row for row in cases if row not in old]))


def _separate(vault, other, plan, branch, base, mark):
    """Grava o que `_plan` montou: primeiro as cópias, depois a retirada. Repetir depois de uma parada chega ao mesmo resultado."""
    from .cases import CANDIDATES, CASES
    from .gitstore import git, has_remote
    from .views import write_views
    _each(lambda item: write_json(other.path(item[0], item[1]["id"]), item[1]), [(c, entry) for c in COLLECTIONS for entry in plan["copies"][c].values()])
    _each(lambda item: write_json(other.root / "history" / item[0].name, item[1]), list(plan["hidden"].items()))
    write_json(other.root / "memory.json", plan["private_metadata"])
    write_views(other, linked(other.snapshot()))
    old, cases = plan["cases"]
    if cases:
        before = read_json(other.root / CASES) if (other.root / CASES).exists() else []
        write_json(other.root / CASES, before + [row for row in cases if row not in before])
    candidates = vault.root / CANDIDATES  # ainda sem aprovação, e também sem dizer de que projeto vieram
    if candidates.exists():
        kept = other.root / CANDIDATES
        kept.parent.mkdir(parents=True, exist_ok=True)
        with kept.open("a", encoding="utf-8") as stream:
            stream.write(candidates.read_text(encoding="utf-8"))
        candidates.unlink()
    if branch and git(vault.root, "rev-parse", "HEAD").stdout.strip() != base and not mark.get("guardado"):
        # As versões antigas ficam aqui, num arquivo que o Git sabe abrir.
        git(vault.root, "bundle", "create", str(other.root / ("versoes-ate-%s.bundle" % now()[:26].replace(":", "").replace(".", "-"))),
            "HEAD", timeout=GIT_WAIT)
        mark["guardado"] = True
        _save(vault, mark)

    for collection, identifier in plan["removed"]:
        vault.path(collection, identifier).unlink(missing_ok=True)
    for path in plan["hidden"]:
        path.unlink(missing_ok=True)
    _each(lambda item: write_json(vault.path(item[0], item[1]), item[2]), plan["writes"])
    if read_json(vault.root / "memory.json") != plan["metadata"]:
        write_json(vault.root / "memory.json", plan["metadata"])
    if cases and old:
        write_json(vault.root / CASES, old)
    elif cases:
        (vault.root / CASES).unlink()
    write_views(vault, vault.snapshot())
    if branch:
        head = _commit(vault, branch, base)
        (vault.local / "publication.json").unlink(missing_ok=True)
        if head != base and has_remote(vault):
            write_json(vault.local / "publication.json", dict(paths=[], files={}, message="docs: envia a memória deste PC", commit=head, automatic=True))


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
    """Refaz num commit só o que ainda não foi enviado: os commits antigos guardavam o conteúdo do projeto. A branch só muda no
    fim, de uma vez: parar antes deixa o commit antigo no lugar."""
    from .gitstore import git, identify
    git(vault.root, "add", "-A", timeout=GIT_WAIT)
    tree = git(vault.root, "write-tree").stdout.strip()
    if base and tree == git(vault.root, "rev-parse", base + "^{tree}").stdout.strip():
        head = base
    else:
        create = ["commit-tree", tree, *(["-p", base] if base else []), "-m", "docs: separa o que fica só neste PC"]
        done = git(vault.root, *create, check=False)
        if done.returncode:
            identify(vault.root)
            done = git(vault.root, *create)
        head = done.stdout.strip()
    git(vault.root, "update-ref", "refs/heads/" + branch, head)
    return head
