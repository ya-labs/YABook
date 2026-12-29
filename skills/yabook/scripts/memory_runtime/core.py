"""Conhecimento canônico, propostas revisáveis e histórico imutável por revisão."""
from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import pickle
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from background import read_many
from .file_lock import file_lock
from .padroes import ID, SECRET

COLLECTIONS = ("records", "entities", "groups", "episodes")
SCHEMA_VERSION = 2
RECORD_KINDS = ("profile", "preference", "procedure", "knowledge")
WRITE_WAIT = 75  # segundos de espera por outra gravação; o terminal do agente corta o comando em 120
BUSY = "Outra gravação da memória está em andamento. Nada foi alterado: repita o comando."
INTERRUPTED = "Transação interrompida: uma gravação parou no meio. Rode `recover` para concluí-la e repita o comando."
STATES = ("hypothesis", "confirmed", "superseded", "archived")
# Leituras da base por raiz, válidas enquanto a assinatura dos arquivos não mudar.
_SNAPSHOTS = {}
_VALIDATED = {}  # por raiz, a assinatura da última base inteira validada: uma consulta validava a mesma leitura várias vezes
EVIDENCE_TYPES = ("code", "commit", "test", "build", "system", "document", "conversation", "session")
# Níveis não são equivalentes: inspeção estática não comprova execução em APK/ERP.
EVIDENCE_LEVELS = ("static", "automated", "runtime", "manual", "statement", "reported")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HASH = re.compile(r"^[0-9a-f]{64}$")
LINES = re.compile(r"^\d+(?:-\d+)?$")
# Campos controlados pelo runtime; não contam como remoção em atualização.
MANAGED = ("id", "revision", "origin")


def machine_name():
    """Máquina desta instalação (a do YABook Tasks, como nos arquivos por máquina), para métricas."""
    try:
        config = Path(os.environ.get("YABOOK_CONFIG") or "~/.config/yabook/config.json").expanduser()
        name = ((json.loads(config.read_text(encoding="utf-8")).get("tasks") or {}).get("machine") or "")
    except (OSError, ValueError, AttributeError):
        name = ""
    import socket
    return re.sub(r"[^a-z0-9_-]+", "-", (name or socket.gethostname()).lower()).strip("-") or "local"


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value, durable=True):
    """`durable` espera o disco confirmar; sem ele, uma queda de energia pode perder só a última gravação."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".writing-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def same_path(value):
    """Chave comparável: expande ~ e nomes curtos do Windows e ignora barras e caixa onde o sistema ignora."""
    try:
        return os.path.normcase(str(Path(value).expanduser().resolve()))
    except (OSError, RuntimeError, ValueError):
        return os.path.normcase(str(value))


def project_scope(cfg, workspace):
    """Escopo configurado para o workspace, mesmo que a chave grafe o caminho de outro jeito."""
    projects = cfg.get("projects", {})
    if workspace in projects:
        return projects[workspace]
    registered = {same_path(key): scope for key, scope in projects.items()}
    target = same_path(workspace)
    if target in registered:
        return registered[target]
    main = main_worktree(workspace)  # worktree do Git: vale o projeto do repositório principal (#904)
    return registered.get(same_path(main)) if main else None


def main_worktree(folder):
    """Raiz do repositório principal quando `folder` é uma worktree do Git; None nos demais casos.

    Lê só os arquivos do Git, sem abrir processo: o hook roda a cada mensagem. Numa worktree, `.git` é um
    arquivo `gitdir: <repo>/.git/worktrees/<nome>` e o `commondir` desse diretório aponta para `<repo>/.git`."""
    try:
        marker = Path(folder).expanduser().resolve() / ".git"
        if not marker.is_file():
            return None
        text = marker.read_text(encoding="utf-8").strip()
        if not text.startswith("gitdir:"):
            return None
        gitdir = (marker.parent / text[len("gitdir:"):].strip()).resolve()
        common = gitdir / "commondir"
        if not common.is_file():
            return None  # submódulo ou outro uso de `.git` em arquivo: não é worktree
        base = (gitdir / common.read_text(encoding="utf-8").strip()).resolve()
        return str(base.parent) if base.name == ".git" else None
    except (OSError, ValueError):
        return None


def scoped(scope, includes=(), excludes=()):
    """Prefixos são componentes, nunca substring ou prefixo de nome."""
    def matches(prefix):
        return scope[:len(prefix)] == prefix
    return (not includes or any(matches(p) for p in includes)) and not any(
        matches(p) for p in excludes)


def snapshot_entries(snapshot):
    """Visão de conhecimento vigente, sem reescrever bases ou resumos."""
    values = {i: e for c in COLLECTIONS for i, e in snapshot[c].items()}
    def stale(entry, visited):
        if entry["id"] in visited: return True
        visited = visited | {entry["id"]}
        for identifier, revision in entry.get("summary_sources", {}).items():
            member = values.get(identifier)
            if not member or member.get("revision") != revision or member.get("state") in ("archived", "superseded"):
                return True
            if member.get("summary") and stale(member, visited): return True
        return False
    for collection in COLLECTIONS:
        for entry in snapshot[collection].values():
            item = dict(entry, collection=collection, source="own")
            if collection == "records": item.setdefault("kind", "knowledge")
            if collection == "groups": item.setdefault("kind", "collection")
            if collection == "groups" and entry.get("summary") and stale(entry, set()):
                item.pop("summary", None); item["summary_stale"] = True
            yield item


def filled(value):
    return isinstance(value, str) and bool(value.strip())


def texts(value):
    return isinstance(value, list) and all(filled(item) for item in value)


def evidence_problems(entry):
    """Evidência estruturada exigida em itens escritos; leitura aceita formato legado."""
    evidence = entry.get("evidence", [])
    if not isinstance(evidence, list):
        evidence = []  # entry_problems já aponta
    for item in evidence:
        if not isinstance(item, dict) or item.get("type") not in EVIDENCE_TYPES or item.get("level") not in EVIDENCE_LEVELS:
            yield "Evidência (evidence) precisa de type e level válidos: type " + ", ".join(EVIDENCE_TYPES) + \
                "; level " + ", ".join(EVIDENCE_LEVELS)
        if not isinstance(item, dict):
            continue
        if not filled(item.get("ref")):
            yield "Evidência precisa de referência em ref (arquivo e linha, commit ou conversa)"
        if "date" in item and not (isinstance(item["date"], str) and DATE.fullmatch(item["date"])):
            yield "Data de evidência inválida em date (AAAA-MM-DD)"
        # Relato fora da base (sessão de agente) precisa de resumo portátil: verificado e o que faltou.
        if "summary" in item and not (isinstance(item["summary"], str) and 0 < len(item["summary"].strip()) <= 400):
            yield "Resumo de evidência (summary) precisa de texto com até 400 caracteres"
    provenance = entry.get("provenance", [])
    if not isinstance(provenance, list):
        yield "Procedência (provenance) precisa ser lista"
        return
    for item in provenance:
        if not isinstance(item, dict) or not all(filled(item.get(k)) for k in ("agent", "file")):
            yield "Procedência precisa de agent e file"
        if not isinstance(item, dict):
            continue
        if not isinstance(item.get("hash"), str) or not HASH.fullmatch(item["hash"]):
            yield "Procedência precisa de hash SHA-256 do snapshot"
        if "lines" in item and not (isinstance(item["lines"], str) and LINES.fullmatch(item["lines"])):
            yield "Intervalo de linhas inválido em lines (ex.: 10-20)"


def entry_problems(collection, identifier, entry, snapshot, ids):
    """Tudo o que impede o registro de existir na base, uma frase por problema."""
    # Só o identificador: resolver o caminho de cada arquivo custava segundos por consulta.
    # path() continua conferindo o caminho canônico em toda leitura e escrita por ID.
    if not isinstance(identifier, str) or not ID.fullmatch(identifier):
        yield "Coleção ou identificador inválido"
    if entry.get("id") != identifier:
        yield "Registro com id diferente do arquivo"
    if not filled(entry.get("title")):
        yield "Falta o título em title"
    scope = entry.get("scope")
    located = bool(scope) and texts(scope)
    if not located:
        yield 'Escopo (scope) precisa ser lista de textos, ex.: ["Organização", "Projeto"]'
    def inside(group):
        # Escopo inválido já é apontado no próprio registro; aqui não vira um segundo erro.
        place = group.get("scope")
        return not located or not isinstance(place, list) or scope[:len(place)] == place
    if SECRET.search(json.dumps(entry)):
        yield "Possível credencial no conteúdo"
    if any(k in entry for k in ("authorization", "permission_mode", "session_grant")):
        yield "Autorização operacional não pertence à memória"
    if entry.get("state", "confirmed") not in STATES:
        yield "Situação inválida em state: use " + ", ".join(STATES)
    if "priority" in entry and (type(entry["priority"]) is not int or not 0 <= entry["priority"] <= 100):
        yield "Prioridade (priority) precisa ser inteiro entre 0 e 100"
    if entry.get("project_id"):
        project = snapshot["groups"].get(entry["project_id"]) if isinstance(entry["project_id"], str) else None
        if not project or project.get("kind") != "project" or not inside(project):
            yield "Projeto inválido ou fora do escopo em project_id"
    for field in ("keywords", "aliases", "triggers", "errors"):
        if field in entry and not texts(entry[field]):
            yield "Termos de busca inválidos: %s precisa ser lista de textos" % field
    if not isinstance(entry.get("evidence", []), list):
        yield "Evidência (evidence) precisa ser lista de objetos com type, ref e level"
    if collection == "records":
        if entry.get("kind", "knowledge") not in RECORD_KINDS:
            yield "Tipo de memória inválido em kind: use " + ", ".join(RECORD_KINDS)
        if entry.get("authority", "inferred") not in ("explicit", "inferred"):
            yield "Origem da preferência inválida em authority: use explicit ou inferred"
        if entry.get("activation", "conditional") not in ("always", "conditional"):
            yield "Ativação inválida em activation: use always ou conditional"
        if entry.get("activation") == "always" and entry.get("kind") in ("preference", "procedure") and entry.get("authority") != "explicit":
            yield "Aplicação permanente (activation always) exige preferência explícita (authority explicit)"
        for field in ("actions", "remind_on"):  # valor de versão mais nova não pode travar a leitura; o lote confere o nome
            if field in entry and not texts(entry[field]):
                yield "%s precisa ser lista de textos" % field
        for field, meaning in (("content", "o conteúdo"), ("application", "quando e como aplicar")):
            if not filled(entry.get(field)):
                yield "Conhecimento precisa de texto em %s: %s" % (field, meaning)
        if entry.get("state") == "confirmed" and not entry.get("evidence"):
            yield "Conhecimento confirmado precisa de evidência em evidence"
    elif isinstance(entry.get("kind"), (list, dict)):
        yield "Tipo inválido em kind: precisa ser texto"
    if collection == "episodes":
        for field in ("objective", "context", "outcome"):
            if not filled(entry.get(field)):
                yield "Experiência incompleta: %s precisa de texto" % field
        for field in ("actions", "validation"):
            if not entry.get(field) or not texts(entry[field]):
                yield "Experiência incompleta: %s precisa ser lista de textos" % field
        if entry.get("state") == "confirmed" and not entry.get("evidence"):
            yield "Experiência confirmada precisa de evidência em evidence"
    links = {}
    for field in ("members", "entities", "episodes", "learnings"):
        links[field] = entry.get(field, [])
        if not isinstance(links[field], list) or not all(isinstance(item, str) for item in links[field]):
            yield "%s precisa ser lista de IDs" % field
            links[field] = []
        for reference in links[field]:
            if reference not in ids:
                yield "Referência inexistente em %s: %s" % (field, reference)
    if any(i in ids and i not in snapshot["episodes"] for i in links["episodes"]):
        yield "Experiência precisa referenciar episodes"
    if any(i in ids and i not in snapshot["records"] for i in links["learnings"]):
        yield "Aprendizado precisa referenciar records"
    relations = entry.get("relations", [])
    if not isinstance(relations, list) or not all(isinstance(r, dict) and isinstance(r.get("target"), str) and
                                                  r["target"] in ids and r.get("type") for r in relations):
        yield "Relação inválida em relations: cada item precisa de type e de target com ID existente"
    if collection == "groups":
        if not isinstance(entry.get("summary", ""), str):
            yield "Resumo inválido em summary: precisa ser texto; sem resumo, retire o campo"
        if entry.get("summary"):
            sources = entry.get("summary_sources", {})
            if not isinstance(sources, dict) or set(sources) != set(links["members"]):
                yield "Resumo precisa referenciar todos os membros em summary_sources"
        if entry.get("kind", "collection") not in ("project", "topic", "collection"):
            yield "Tipo de grupo inválido em kind: use project, topic ou collection"
        visited = {identifier}
        parent, child = entry.get("parent"), entry
        while parent:
            if not isinstance(parent, str) or parent in visited or parent not in snapshot["groups"]:
                yield "Hierarquia de grupos cíclica ou inexistente em parent"
                break
            ancestor = snapshot["groups"][parent]
            places = child.get("scope"), ancestor.get("scope")
            if all(isinstance(place, list) for place in places) and places[0][:len(places[1])] != places[1]:
                yield "Grupo filho fora do escopo do pai"
                break
            visited.add(parent); parent = ancestor.get("parent"); child = ancestor


def snapshot_problems(snapshot):
    """(coleção, id, problema) de toda a base, na ordem da leitura."""
    ids = {identifier for c in COLLECTIONS for identifier in snapshot[c]}
    if len(ids) != sum(len(snapshot[c]) for c in COLLECTIONS):
        yield None, None, "IDs devem ser únicos na base"
    for collection in COLLECTIONS:
        for identifier, entry in snapshot[collection].items():
            for problem in entry_problems(collection, identifier, entry, snapshot, ids):
                yield collection, identifier, problem


def stale_groups(snapshot):
    return {e["id"] for e in snapshot_entries(snapshot) if e["collection"] == "groups" and e.get("summary_stale")}


class Vault:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.local = self.root / ".yabook-local"
        self._mutex = threading.RLock()
        self._lock_depth = 0
        self._writing = False

    def path(self, collection, identifier):
        if collection not in COLLECTIONS or not isinstance(identifier, str) or not ID.fullmatch(identifier):
            raise ValueError("Coleção ou identificador inválido")
        path = self.root / collection / (identifier + ".json")
        if (self.root / collection).is_symlink() or path.resolve().parent != (self.root / collection).resolve() or path.is_symlink():
            raise ValueError("Caminho canônico inválido")
        return path

    def bootstrap(self, owner):
        if not isinstance(owner, str) or not ID.fullmatch(owner):
            raise ValueError("Proprietário inválido")
        if (self.root / "memory.json").exists():
            metadata = read_json(self.root / "memory.json")
            if metadata["owner"] != owner:
                raise ValueError("Esta base é de outro dono: repita com --owner %s, ou informe outra pasta em --root" % metadata["owner"])
            if metadata["schema_version"] not in (1, SCHEMA_VERSION):
                raise ValueError("Esta base está no formato %s, que esta versão não lê: atualize o YABook" % metadata["schema_version"])
            self._complete()
            return metadata
        # Sobra de um início interrompido antes do memory.json é nossa; qualquer outra coisa, não.
        if self.root.exists() and any(p.name != ".yabook-local" and not p.name.startswith(".writing-") for p in self.root.iterdir()):
            raise ValueError("Destino não vazio: a pasta já tem arquivos ou Git e não é uma base. Informe em --root uma pasta nova ou vazia")
        self.root.mkdir(parents=True, exist_ok=True)
        metadata = {"schema_version": SCHEMA_VERSION, "vault_id": str(uuid.uuid4()), "owner": owner,
                    "created_at": now()}
        write_json(self.root / "memory.json", metadata)
        self._complete()
        return metadata

    def _complete(self):
        """Pastas e .gitignore que faltarem, também quando o início anterior parou no meio."""
        for collection in COLLECTIONS + ("history",):
            (self.root / collection).mkdir(exist_ok=True)
        if not (self.root / ".gitignore").exists():
            (self.root / ".gitignore").write_text(".yabook-local/\n__pycache__/\n", encoding="utf-8")

    @contextlib.contextmanager
    def lock(self):
        with self._mutex:
            if self._lock_depth:
                yield
                return
            self.local.mkdir(parents=True, exist_ok=True)
            with (self.local / "lock").open("a", encoding="utf-8") as stream, file_lock(stream):
                self._lock_depth += 1
                try:
                    yield
                finally:
                    self._lock_depth -= 1

    @contextlib.contextmanager
    def writing(self, timeout=WRITE_WAIT):
        """Uma gravação por vez, da conferência ao commit; quem só lê não espera por ela. Vem sempre antes de `lock`."""
        with self._mutex:
            if self._writing:
                yield
                return
            try:
                self.local.mkdir(parents=True, exist_ok=True)
                stream = (self.local / "escrita.lock").open("a", encoding="utf-8")
            except OSError as error:
                if error.errno not in (errno.EROFS, errno.EACCES, errno.EPERM):
                    raise
                stream = None  # sandbox somente leitura: a gravação falha adiante e vai para a fila
            if stream is None:
                yield
                return
            with stream:
                held = file_lock(stream, timeout=timeout)
                try:
                    held.__enter__()
                except BlockingIOError:
                    raise ValueError(BUSY) from None
                self._writing = True
                try:
                    yield
                finally:
                    self._writing = False
                    held.__exit__(None, None, None)

    def snapshot(self, read_only=False):
        if read_only:
            # Leitura compartilha a trava existente, sem criar diretório/arquivo.
            lock = self.local / "lock"
            try:
                stream = lock.open("r", encoding="utf-8")
            except FileNotFoundError:
                try:
                    data = self._snapshot()
                except (OSError, ValueError):
                    if lock.exists():
                        return self.snapshot(read_only=True)
                    raise
                # Um escritor pode ter começado durante a primeira leitura.
                if lock.exists():
                    return self.snapshot(read_only=True)
                if (self.local / "transaction.json").exists():
                    raise ValueError(INTERRUPTED)
                return data
            with stream, file_lock(stream, shared=True):
                if (self.local / "transaction.json").exists():
                    raise ValueError(INTERRUPTED)
                return self._snapshot()
        try:
            with self.lock():
                if (self.local / "transaction.json").exists():
                    raise ValueError(INTERRUPTED)
                return self._snapshot()
        except OSError as error:
            # Sandbox de agente monta a base como somente leitura: consulta sem trava.
            # Escritas continuam exigindo a trava e falham nesse ambiente.
            if error.errno not in (errno.EROFS, errno.EACCES, errno.EPERM) or self._lock_depth:
                raise
            if (self.local / "transaction.json").exists():
                raise ValueError(INTERRUPTED)
            return self._snapshot()

    def _stamp(self):
        """Assinatura barata da base: nome, data e tamanho de cada arquivo (scandir não faz stat extra no Windows)."""
        info = (self.root / "memory.json").stat()
        parts = [(info.st_mtime_ns, info.st_size)]
        for collection in COLLECTIONS:
            folder = self.root / collection
            try:
                entries = tuple(sorted((e.name, e.is_symlink(), e.stat().st_mtime_ns, e.stat().st_size)
                                       for e in os.scandir(folder) if e.name.endswith(".json")))
            except FileNotFoundError:
                entries = None
            parts.append((collection, folder.is_symlink(), entries))
        return tuple(parts)

    def _snapshot(self):
        # Uma consulta do hook lia a base inteira várias vezes; a cópia em memória vale enquanto
        # nenhum arquivo mudar. Quem recebe pode alterar o resultado: devolve sempre uma cópia.
        try:
            stamp = self._stamp()
        except OSError:
            stamp = None
        if stamp is None:  # sem assinatura, a leitura não é a da cópia: `valid_snapshot` precisa conferir de novo
            _SNAPSHOTS.pop(str(self.root), None)
        cached = _SNAPSHOTS.get(str(self.root))
        if stamp is not None and cached and cached[0] == stamp:
            return pickle.loads(cached[1])  # cópia própria, bem mais rápida que `copy.deepcopy`
        previous = (cached[0], pickle.loads(cached[1])) if stamp is not None and cached else None
        data = self._read_snapshot(previous, stamp)
        if stamp is not None:
            _SNAPSHOTS[str(self.root)] = (stamp, pickle.dumps(data, pickle.HIGHEST_PROTOCOL))
        return data

    def _read_snapshot(self, cached=None, stamp=None):
        """cached: (assinatura, dados) da leitura anterior; só o arquivo que mudou é lido de novo."""
        same = {c: {} for c in COLLECTIONS}
        if cached:
            for (collection, _, old), (_, _, new) in zip(cached[0][1:], stamp[1:]):
                known = set(old or ()) & set(new or ())
                same[collection] = {name[:-5]: cached[1][collection].get(name[:-5]) for name, *_ in known}
        metadata = read_json(self.root / "memory.json")
        if metadata.get("schema_version") not in (1, SCHEMA_VERSION):
            raise ValueError("Formato de memória não suportado")
        data = {c: {} for c in COLLECTIONS}
        for collection in COLLECTIONS:
            if (self.root / collection).is_symlink():
                raise ValueError("Symlink em coleção canônica")
            paths = sorted((self.root / collection).glob("*.json"))
            if any(path.is_symlink() for path in paths):
                raise ValueError("Symlink em armazenamento canônico")
            entries = {path.stem: same[collection].get(path.stem) for path in paths}
            changed = [path for path in paths if not entries[path.stem]]
            entries.update(zip((path.stem for path in changed), read_many(changed, read_json)))
            for path in paths:
                entry = entries[path.stem]
                if entry.get("id") != path.stem:
                    raise ValueError("ID e arquivo divergentes")
                data[collection][path.stem] = entry
        return {"metadata": metadata, **data}

    def valid_snapshot(self):
        """Leitura validada; a partir da segunda leitura, a mesma base sem arquivo alterado não é conferida de novo."""
        key = str(self.root)
        before = _SNAPSHOTS.get(key)
        data = self.snapshot()
        current = _SNAPSHOTS.get(key)
        # Só vale quando a leitura veio, sem troca no meio, da cópia que já foi conferida.
        if current is None or current is not before or _VALIDATED.get(key) != current[0]:
            self.validate(data)
            if current is not None and current is before:
                _VALIDATED[key] = current[0]
        return data

    def linked(self, snapshot):
        """Na base que fica só neste PC (#1114), as ligações ao conhecimento geral apontam para a outra base."""
        from . import so_neste_pc
        return so_neste_pc.linked(snapshot) if so_neste_pc.is_private(self) else snapshot

    def validate(self, snapshot):
        for collection, identifier, problem in snapshot_problems(self.linked(snapshot)):
            raise ValueError("%s/%s: %s" % (collection, identifier, problem) if identifier else problem)

    def prepare(self, changes, assessment, actor, expected_base_hash=None, dry_run=False):
        from .lote import LoteError, assessment_problems, personal_data, plan
        # dry_run valida o resultado sem trava nem gravação (sandbox somente leitura).
        from .so_neste_pc import clashes, refuse, shared_ids
        known = shared_ids(self)
        with (contextlib.nullcontext() if dry_run else self.lock()):
            before = self.snapshot()
            if expected_base_hash is not None and digest(before) != expected_base_hash:
                raise ValueError("Base mudou durante a curadoria; reavaliar aprendizado")
            proposed, previous, problems = plan(before, changes, known=known)
            problems = assessment_problems(assessment) + problems + personal_data(before, changes, assessment, actor)
            problems += refuse(self, before, changes) + (clashes(changes, known) if known else [])
            if problems:
                raise LoteError(problems)
            for change in changes:
                if change["collection"] != "metadata":
                    self.path(change["collection"], change["id"])
            # A atualização de formato é parte da proposta, nunca efeito de uma leitura.
            if any(c["collection"] == "episodes" or isinstance(c.get("value"), dict) and any(k in c["value"] for k in
                   ("kind", "parent", "keywords", "aliases", "triggers", "activation", "episodes")) for c in changes):
                proposed["metadata"]["schema_version"] = SCHEMA_VERSION
            stale = sorted(stale_groups(proposed) - stale_groups(before))
            from .views import render_views
            derived = render_views(self.linked(proposed))
            affected_views = [p for p, content in derived.items() if not (self.root / p).exists() or
                              (self.root / p).read_text(encoding="utf-8") != content]
            affected_views += [p.relative_to(self.root).as_posix() for p in (self.root / "views/topics").glob("*.md")
                               if p.relative_to(self.root).as_posix() not in derived]
            proposal = {"id": "P-" + uuid.uuid4().hex[:16], "base_hash": digest(before),
                        "created_at": now(), "actor": actor, "machine": machine_name(), "assessment": assessment,
                        "changes": changes, "previous": previous, "result": proposed,
                        "stale_summaries": stale, "derived_views": sorted(affected_views)}
            if proposed["metadata"] != before["metadata"]:
                proposal["previous_metadata"] = before["metadata"]
            proposal["approval_hash"] = digest(proposal)
            if not dry_run:
                write_json(self.local / "proposals" / (proposal["id"] + ".json"), proposal)
            return proposal

    def proposal(self, identifier=None):
        pending = sorted((self.local / "proposals").glob("P-*.json"))
        if identifier is None:
            if len(pending) != 1:
                raise ValueError("Informe o ID: nenhuma proposta ou aprovação ambígua")
            path = pending[0]
        else:
            if not ID.fullmatch(identifier):
                raise ValueError("ID inválido")
            path = self.local / "proposals" / (identifier + ".json")
            if not path.exists():
                raise ValueError("Proposta inexistente: " + identifier)
        proposal = read_json(path)
        value = dict(proposal)
        expected = value.pop("approval_hash")
        if digest(value) != expected:
            raise ValueError("Proposta foi alterada; prepare nova prévia")
        return proposal

    def discard(self, identifier):
        """Descarta proposta pendente; a base canônica não muda."""
        proposal = self.proposal(identifier)
        (self.local / "proposals" / (proposal["id"] + ".json")).unlink()
        # Registro local só para métricas: o descarte não muda a base canônica.
        with (self.local / "descartes.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(ts=now(), proposal=proposal["id"], actor=proposal.get("actor"),
                                         machine=proposal.get("machine") or machine_name())) + "\n")
        return {"status": "discarded", "proposal": proposal["id"]}

    def apply(self, identifier, approval_hash):
        with self.lock():
            if (self.local / "transaction.json").exists():
                raise ValueError(INTERRUPTED)
            proposal = self.proposal(identifier)
            if approval_hash != proposal["approval_hash"]:
                raise ValueError("Aprovação não corresponde ao conteúdo apresentado")
            if digest(self.snapshot()) != proposal["base_hash"]:
                raise ValueError("Base mudou; reavaliar proposta")
            self.validate(proposal["result"])
            from .so_neste_pc import refuse
            if refused := refuse(self, self.snapshot(), proposal["changes"]):  # proposta anterior à marca
                raise ValueError(" ".join(refused))
            write_json(self.local / "transaction.json", proposal)
            return self._finish(proposal)

    def _finish(self, proposal):
        paths = [self.path(c["collection"], c["id"]).relative_to(self.root).as_posix() for c in proposal["changes"]
                 if c["collection"] != "metadata"]
        metadata_path = self.root / "memory.json"
        if read_json(metadata_path) != proposal["result"]["metadata"]:
            write_json(metadata_path, proposal["result"]["metadata"])
            paths.append("memory.json")
        try:
            current = self._snapshot()  # uma leitura da base, em vez de conferir o caminho e abrir cada arquivo
        except (OSError, ValueError):
            current = {c: {} for c in COLLECTIONS}  # recuperação sobre base ilegível: confere um a um
        for collection in COLLECTIONS:
            expected = proposal["result"][collection]
            for path in (self.root / collection).glob("*.json"):
                if path.stem not in expected:
                    path.unlink()
                    paths.append(path.relative_to(self.root).as_posix())
            for identifier, value in expected.items():
                if current[collection].get(identifier) == value:
                    continue
                path = self.path(collection, identifier)
                if not path.exists() or read_json(path) != value:
                    write_json(path, value)
                    paths.append(path.relative_to(self.root).as_posix())
        # Histórico permanente proporcional aos itens alterados; o journal mantém o resultado completo.
        items = [dict(collection=c["collection"], id=c["id"], delete=bool(c.get("delete")),
                      remove_fields=c.get("remove_fields", []),
                      before=proposal.get("previous", {}).get(c["collection"] + "/" + c["id"]),
                      after=proposal["result"][c["collection"]].get(c["id"])) for c in proposal["changes"]]
        receipt = {"proposal": proposal["id"], "approval_hash": proposal["approval_hash"],
                   "created_at": proposal["created_at"],
                   "actor": proposal["actor"], "machine": proposal.get("machine"),
                   "assessment": proposal["assessment"],
                   "changes": items, "base_hash": proposal["base_hash"],
                   "result_hash": digest(proposal["result"])}
        if "previous_metadata" in proposal:
            receipt["metadata"] = dict(before=proposal["previous_metadata"], after=proposal["result"]["metadata"])
        history = self.root / "history" / (proposal["id"] + ".json")
        write_json(history, receipt)
        paths.append(history.relative_to(self.root).as_posix())
        from .views import write_views
        paths.extend(write_views(self, self.linked(proposal["result"])))
        # No recover, o que a tentativa interrompida já gravou não difere mais, mas também precisa ser publicado.
        paths.extend(proposal.get("derived_views", []))
        if "previous_metadata" in proposal:
            paths.append("memory.json")
        if (self.root / ".git").exists():
            from .gitstore import has_commit, publication_intent
            if not has_commit(self.root):
                paths += ["memory.json", ".gitignore"]
            automatic = proposal["assessment"].get("learning", {}).get("execution") == "automatic"
            publication_intent(self, paths, "docs: aplica memória " + proposal["id"], automatic)
        from . import so_neste_pc
        so_neste_pc.deleted(self, proposal["changes"])
        pending = self.local / "proposals" / (proposal["id"] + ".json")
        pending.unlink(missing_ok=True)
        (self.local / "transaction.json").unlink(missing_ok=True)
        return {"proposal": proposal["id"], "paths": sorted(set(paths)), "result_hash": receipt["result_hash"],
                "stale_summaries": proposal.get("stale_summaries", [])}

    def recover(self):
        with self.lock():
            if not (self.local / "transaction.json").exists():
                return dict(status="unchanged", mensagem="Nada a recuperar: nenhuma gravação ficou pela metade.")
            for folder in (self.root, *(self.root / name for name in (*COLLECTIONS, "history", "views", "views/topics"))):
                for partial in folder.glob(".writing-*"):  # sobra de quem parou; sob a trava ninguém mais escreve
                    partial.unlink()
            proposal = read_json(self.local / "transaction.json")
            value = dict(proposal)
            expected = value.pop("approval_hash")
            if digest(value) != expected:
                raise ValueError("Journal alterado")
            self.validate(proposal["result"])
            return self._finish(proposal)

    def entries(self, includes=(), excludes=(), include_archived=False):
        from .so_neste_pc import merge
        snapshot = self.snapshot()
        self.validate(snapshot)
        for item in merge(self, list(snapshot_entries(snapshot))):
            if scoped(item["scope"], includes, excludes) and (include_archived or item.get("state") not in ("archived", "superseded")):
                yield item

    def review(self):
        seen, findings = {}, []
        for key, item in self.snapshot()["metadata"].get("source_sync", {}).get("entries", {}).items():
            if item.get("decision") == "pending":
                findings.append(dict(kind="source_sync_pending", id=key, source=item["source"],
                                     target=item.get("target"), reasons=[item["reason"]]))
        for path in sorted((self.local / "proposals").glob("P-*.json")):
            proposal = self.proposal(path.stem)
            findings.append({"kind": "pending_proposal", "id": proposal["id"],
                             "reasons": proposal["assessment"].get("learning", {}).get("review_reasons", [])})
        for entry in self.entries(include_archived=True):
            key = (tuple(entry["scope"]), " ".join(entry.get("content", entry["title"]).casefold().split()))
            if key in seen:
                findings.append({"kind": "possible_duplicate", "ids": [seen[key], entry["id"]]})
            seen[key] = entry["id"]
            if entry.get("state") == "hypothesis" or entry.get("summary_stale"):
                findings.append({"kind": "needs_review", "id": entry["id"]})
        return findings
