"""Leitura e escrita única das tarefas, usada por comandos, hooks e servidor."""
import contextlib
import datetime
import hashlib
import os
import pickle
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path

from background import read_many
from memory_runtime.file_lock import file_lock
from . import fmt, materials, substeps
from .precommit_hook import find_terms, unread

FORMAT = 1
TIPOS = ("demanda", "projeto", "especificacao", "issue", "tarefa", "pergunta")
MOTIVOS_CONCLUSAO = ("entregue", "repassada", "cancelada")
PAPEIS = ("entrada", "pronto", "ativo", "validacao", "concluido", "arquivado")
NIVEIS = ("epico", "historia", "tarefa")
TIPOS_TRABALHO = ("ideia", "feature", "correcao", "estudo")  # `tipo` já diz se o card é issue, demanda ou tarefa
CHILD_LEVEL = {"epico": "historia", "historia": "tarefa"}
ORDER = ("id", "numero", "tipo", "nivel", "titulo", "descricao", "relatorio_conclusao", "coluna", "ordem", "pai", "assunto", "assuntos_secundarios", "frente_dona", "fora_do_plano", "tipo_trabalho", "indicador", "projeto", "demanda", "issue", "prioridade", "size", "size_manual", "fatores_estimativa", "motivo_estimativa", "estimativa",
         "cobertura_estimativa", "reestimativas", "rodada", "pessoal", "subetapas", "entrega", "conversas",
         "prazo", "proximo_passo", "ficha", "aguardando", "aguardando_desde", "aguardando_em", "aguardando_pergunta", "interrompido", "sobre", "destinatario", "enviada_em", "resposta", "dependencias", "refs", "links", "anotacoes_seq", "anotacoes", "anexos", "documentos_gerais", "documentos", "documentos_desligados", "criada", "atualizada")
# Datas, ids e escolhas de lista: mudar só isto não grava texto.
NOT_TEXT = {"coluna", "ordem", "nivel", "tipo", "pai", "frente_dona", "prazo", "criada", "atualizada", "aguardando_desde", "aguardando_em",
            "tipo_trabalho", "indicador", "cobertura_estimativa", "fatores_estimativa", "dependencias", "motivo_conclusao"}
REF_PREFIXES = ("confidencial", "yabook", "github")
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
_ISSUE = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+#\d+")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

DEFAULT_CONFIG = """formato: 1
rotulos:
  demanda: Demanda
  projeto: Projeto
  especificacao: Especificação
  issue: Issue
ficha:
  horas_dia: 8
  arredondamento: 1
"""

DEFAULT_QUADRO = """colunas:
  - {id: backlog, nome: Backlog, papel: entrada}
  - {id: pronto, nome: Pronto para dev, papel: pronto}
  - {id: andamento, nome: Em andamento, papel: ativo}
  - {id: testes, nome: Testes, papel: validacao}
  - {id: concluido, nome: Concluído, papel: concluido}
  - {id: arquivado, nome: Arquivado, papel: arquivado}
"""

README = """# YABook Tasks

Repositório de dados pessoal do YABook Tasks, mantido pelos comandos `task` e
pelos hooks do plugin YABook.

Os campos versionados usam texto técnico e genérico. Dados sensíveis ficam no
complemento confidencial local e entram aqui apenas como referência.
"""

GITIGNORE = """local/
.writing-*
"""

# O id do anexo é o hash do conteúdo: o Git não pode trocar a quebra de linha entre as máquinas.
ATTRIBUTES = "anexos-tasks/** -text\n"

DATA_DIRS = ("tarefas", "eventos", "horas", "fichas")
BATCH = 128  # arquivos lidos por vez: o texto de todos juntos não fica na memória
FRESH_NS = 2_000_000_000  # duas gravações próximas podem ter a mesma data de alteração


class Conflict(ValueError):
    """A tarefa mudou depois da leitura; recarregar antes de gravar."""


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def revision(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def slug(text, limit=48):
    import unicodedata
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:limit].strip("-") or "tarefa"


def _patient(action):
    """No Windows, trocar e ler o mesmo arquivo ao mesmo tempo é recusado por um instante: tenta de novo."""
    for wait in (0.02, 0.05, 0.1, 0.2, 0.3, 0.5):
        try:
            return action()
        except PermissionError:
            time.sleep(wait)
    return action()


def _whole(action):
    """Arquivo que some entre a listagem e a leitura: o Git ou outro programa mudou a pasta, e tudo é lido de novo."""
    for wait in (0.02, 0.05, 0.1, 0.2):
        try:
            return action()
        except FileNotFoundError:
            time.sleep(wait)
    return action()


def read_text(path):
    return _patient(lambda: path.read_text(encoding="utf-8"))


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".writing-")
    try:
        binary = isinstance(text, bytes)
        options = {} if binary else {"encoding": "utf-8", "newline": "\n"}
        with os.fdopen(fd, "wb" if binary else "w", **options) as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        _patient(lambda: os.replace(temporary, path))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def local_only(tasks):
    """Quadro só neste PC (#999). Com `repository` na configuração, deixa de ser sem mais nada."""
    return bool(tasks.get("local_only")) and not tasks.get("repository")


def is_data_repo(root):
    root = Path(root)
    return (root / "config.yml").is_file() and (root / "quadro.yml").is_file()


def ensure_attributes(root):
    """Acrescenta a regra dos anexos ao .gitattributes, preservando o que a pessoa tiver nele."""
    path = Path(root) / ".gitattributes"
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    if ATTRIBUTES.strip() in (line.strip() for line in current.splitlines()):
        return False
    atomic_write(path, current + ("\n" if current and not current.endswith("\n") else "") + ATTRIBUTES)
    return True


def scaffold(root, hook_source=None):
    """Cria a estrutura inicial sem sobrescrever arquivos existentes."""
    root = Path(root)
    created = []
    for name, content in (("README.md", README), ("config.yml", DEFAULT_CONFIG),
                          ("quadro.yml", DEFAULT_QUADRO), (".gitignore", GITIGNORE)):
        if not (root / name).exists():
            atomic_write(root / name, content)
            created.append(name)
    if ensure_attributes(root):
        created.append(".gitattributes")
    for directory in DATA_DIRS:
        keep = root / directory / ".gitkeep"
        if not keep.exists():
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_text("", encoding="utf-8")
            created.append(directory + "/.gitkeep")
    hook = root / ".githooks" / "pre-commit"
    if not hook.exists():
        hook.parent.mkdir(parents=True, exist_ok=True)
        source = Path(hook_source or Path(__file__).with_name("precommit_hook.py"))
        hook.write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))  # o `sh` não aceita o fim de linha do Windows
        rules = root / ".gitattributes"
        rules.write_bytes(rules.read_bytes() + b".githooks/pre-commit text eol=lf\n")
        created.append(".githooks/pre-commit")
    hook.chmod(0o755)
    return created


def infer_level(data, index):
    """Sem `nivel` explícito, o filho assume o nível abaixo do pai."""
    if data.get("pai") and not data.get("nivel"):
        parent = index.get(data["pai"]) or {}
        if parent.get("nivel") in CHILD_LEVEL:
            data["nivel"] = CHILD_LEVEL[parent["nivel"]]
    return data


def promote_story_parent(data, index):
    """Resolve uma história planejada que passou a agrupar outras histórias."""
    parent = index.get(data.get("pai"))
    if data.get("nivel") != "historia" or not parent or parent.get("nivel") != "historia":
        return None
    if any(parent.get(key) for key in ("issue", "branch", "demanda")):
        raise ValueError("A história %s já é uma entrega. Crie um épico acima e vincule as histórias a ele." % parent["id"])
    promoted = {parent["id"]: "epico"}
    for node in index.values():
        if node.get("pai") == parent["id"] and node.get("nivel") == "tarefa":
            promoted[node["id"]] = "historia"
    for identifier, level in promoted.items():
        index[identifier] = dict(index[identifier], nivel=level)
    return promoted


def check_tree(index, ids=None):
    """Valida os vínculos alterados e a profundidade de seus descendentes."""
    affected = set(index if ids is None else ids)
    for identifier, data in index.items():
        path, seen, current = [], set(), data
        while current and current["id"] not in seen:
            path.append(current)
            seen.add(current["id"])
            current = index.get(current.get("pai"))
        if not affected.intersection(seen):
            continue
        if current:
            raise ValueError("Hierarquia formaria um ciclo: " + identifier)
        if sum(node.get("nivel") == "epico" for node in path) > 2:
            raise ValueError("Hierarquia permite até dois níveis de épico: " + identifier)
        if identifier not in affected:
            continue
        nivel, pai = data.get("nivel"), data.get("pai")
        if data.get("tipo") == "pergunta" and (nivel or pai):
            raise ValueError("Pergunta não tem nível nem pai; use `sobre`: " + identifier)
        if nivel is not None and nivel not in NIVEIS:
            raise ValueError("Nível inválido em %s: %r; use %s" % (identifier, nivel, ", ".join(NIVEIS)))
        if not pai:
            continue
        parent = index.get(pai)
        if parent is None:
            raise ValueError("Pai inexistente em %s: %s" % (identifier, pai))
        level = parent.get("nivel")
        allowed = {"epico": ("epico", "historia"), "historia": ("tarefa",)}.get(level, ())
        if nivel not in allowed:
            raise ValueError("%s precisa ter nível %s sob %s (%s)" %
                             (identifier, " ou ".join(allowed) or "de um filho de épico ou história", pai, level))


def validate_quadro(quadro):
    columns = quadro.get("colunas") if isinstance(quadro, dict) else None
    if not isinstance(columns, list) or not columns:
        raise ValueError("quadro.yml precisa de `colunas`")
    seen = set()
    for column in columns:
        if not isinstance(column, dict) or not all(isinstance(column.get(k), str) and column[k] for k in ("id", "nome", "papel")):
            raise ValueError("Coluna precisa de id, nome e papel")
        if not _ID.fullmatch(column["id"]) or column["id"] in seen:
            raise ValueError("Id de coluna inválido ou repetido: " + column["id"])
        if column["papel"] not in PAPEIS:
            raise ValueError("Papel inválido: " + column["papel"])
        seen.add(column["id"])
    return columns


_LOCKS, _LOCKS_GUARD = {}, threading.Lock()


@contextlib.contextmanager
def data_lock(root, timeout=None):
    """Trava dos dados, uma por pasta: vale entre processos e pode ser pedida de novo por quem já a tem.

    Com `timeout`, esgotar a espera levanta BlockingIOError."""
    root = Path(root).expanduser().resolve()
    with _LOCKS_GUARD:
        state = _LOCKS.setdefault(os.path.normcase(str(root)), dict(mutex=threading.RLock(), depth=0))
    deadline = None if timeout is None else time.monotonic() + timeout
    if not state["mutex"].acquire(timeout=-1 if timeout is None else timeout):
        raise BlockingIOError("Dados do Tasks em uso")
    try:
        if state["depth"]:
            state["depth"] += 1
            try:
                yield
            finally:
                state["depth"] -= 1
            return
        local = root / "local"
        local.mkdir(parents=True, exist_ok=True)
        with (local / "lock").open("a+", encoding="utf-8") as stream:
            # Sem `timeout`, espera sem limite: o LK_LOCK do Windows desiste em 10 s.
            with file_lock(stream, timeout=None if deadline is None else deadline - time.monotonic()):
                state["depth"] = 1
                try:
                    yield
                finally:
                    state["depth"] = 0
    finally:
        state["mutex"].release()


@contextlib.contextmanager
def append_lock(root):
    """Trava dos acréscimos feitos em hooks: depois de 8 s de espera grava assim mesmo, para o hook não estourar o tempo."""
    with contextlib.ExitStack() as stack:
        with contextlib.suppress(BlockingIOError):
            stack.enter_context(data_lock(root, timeout=8))
        yield


def _refuse_real_base(root):
    """Só a suíte define estas variáveis: teste que abre a base da pessoa falha, mesmo que o erro seja engolido."""
    forbidden = os.environ.get("YABOOK_TESTE_BASE_REAL")
    if not forbidden or os.path.normcase(str(root)) not in map(os.path.normcase, forbidden.split(os.pathsep)):
        return
    if guard := os.environ.get("YABOOK_TESTE_GUARDA"):
        Path(guard, "abriu-a-base-real").touch()
    raise RuntimeError("Um teste tentou abrir a base real do Tasks (%s). Aponte YABOOK_CONFIG para uma pasta temporária "
                       "antes de abrir." % root)


class TaskStore:
    def __init__(self, root, terms=None):
        self.root = Path(root).expanduser().resolve()
        _refuse_real_base(self.root)
        if not is_data_repo(self.root):
            raise ValueError("Repositório de dados do YABook Tasks não encontrado em " + str(self.root))
        self.terms = terms
        if isinstance(terms, (str, Path)):
            from .terms_reading import first
            self.terms = first(terms)

        self._parsed, self._shared = {}, {}
        self._reading, self._sharing = threading.Lock(), threading.Lock()

    # Configuração -------------------------------------------------------
    def config(self):
        data = fmt.loads(read_text(self.root / "config.yml"))
        if data.get("formato") != FORMAT:
            raise ValueError("Formato do repositório de dados não suportado: %r" % data.get("formato"))
        return data

    def columns(self):
        return validate_quadro(fmt.loads(read_text(self.root / "quadro.yml")))

    def column_ids(self, papel=None):
        return [c["id"] for c in self.columns() if papel is None or c["papel"] == papel]

    # Concorrência ------------------------------------------------------
    def lock(self, timeout=None):
        return data_lock(self.root, timeout)

    # Tarefas -----------------------------------------------------------
    def resolve(self, identifier):
        """`@n` vira o id da tarefa de número n; ids seguem como estão. Número repetido é recusado."""
        if isinstance(identifier, str) and identifier.startswith("@") and identifier[1:].isdigit():
            number = int(identifier[1:])
            found = [t["data"] for t in self.list() if t["data"].get("numero") == number]
            if not found:
                raise KeyError("Tarefa inexistente: " + identifier)
            if len(found) > 1:
                raise ValueError("%s está repetido; use o id da tarefa: %s" % (
                    identifier, "; ".join("%s (%s)" % (data["id"], data["titulo"]) for data in found)))
            return found[0]["id"]
        if isinstance(identifier, str) and identifier.isdigit() and not (self.root / "tarefas" / (identifier + ".md")).is_file():
            titles = ["@%s «%s»" % (identifier, t["data"]["titulo"]) for t in self.list() if t["data"].get("numero") == int(identifier)]
            if titles:
                raise KeyError("Tarefa inexistente: %s. Você quis dizer %s? Repita com @%s" % (identifier, "; ".join(titles), identifier))
        return identifier

    def next_number(self):
        return max((t["data"].get("numero") or 0 for t in self.view()), default=0) + 1

    def number_all(self, fix_duplicates=False, cfg=None):
        """Numera as tarefas sem número pela ordem de criação; com `fix_duplicates`, renumera as repetidas
        (a mais antiga mantém o número) e acompanha o nome do anexo de contexto do épico."""
        from . import materials, subjects
        with self.lock():
            tasks = sorted(self.list(), key=lambda t: (t["data"].get("criada") or "", t["data"]["id"]))
            top = max((t["data"].get("numero") or 0 for t in tasks), default=0)
            seen, changed = set(), []
            for task in tasks:
                number = task["data"].get("numero")
                if number and (number not in seen or not fix_duplicates):
                    seen.add(number)
                    continue
                top += 1
                data = dict(task["data"], numero=top)
                change, blobs = dict(id=data["id"], numero=top), {}
                if number:
                    change["anterior"] = number
                    blobs = materials.rename(self, cfg or {}, data, "contexto-%s.md" % number, "contexto-%s.md" % top)
                materials.write_blobs(blobs)
                self.save(data, task["body"], task["revision"], touch=False)
                materials.drop_blobs(blobs)
                if blobs:
                    subjects.follow(self, data["id"], {"contexto-%s.md" % number: "contexto-%s.md" % top})
                changed.append(change)
            return changed

    def duplicate_numbers(self):
        counts = {}
        for task in self.list():
            number = task["data"].get("numero")
            if number:
                counts.setdefault(number, []).append(task["data"]["id"])
        return {n: ids for n, ids in counts.items() if len(ids) > 1}

    def path(self, identifier):
        identifier = self.resolve(identifier)
        if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
            raise ValueError("Id de tarefa inválido: %r" % (identifier,))
        return self.root / "tarefas" / (identifier + ".md")

    def get(self, identifier):
        path = self.path(identifier)
        if not path.is_file():
            raise KeyError("Tarefa inexistente: " + identifier)
        text = read_text(path)
        data, body = fmt.split_frontmatter(text)
        return dict(data=data, body=body, revision=revision(text))

    def _stamps(self):
        """[(arquivo, data e tamanho)] das tarefas, lido antes do conteúdo: se o arquivo mudar no meio, a próxima chamada relê."""
        paths = sorted((self.root / "tarefas").glob("*.md"))
        stats = [_patient(path.stat) for path in paths]
        return [(path, (stat.st_mtime_ns, stat.st_size)) for path, stat in zip(paths, stats)]

    def _read(self):
        """[(arquivo, marca, tarefa ou None, guardado)] em dia; quem chega junto espera a mesma leitura dos arquivos."""
        with self._reading:
            return _whole(self._read_now)

    def _read_now(self):
        known, parsed, result = self._parsed, {}, []
        stamped = self._stamps()
        changed = [path for path, stamp in stamped if path.name not in known or known[path.name][0] != stamp]
        texts = (text for start in range(0, len(changed), BATCH) for text in read_many(changed[start:start + BATCH], read_text))
        for path, stamp in stamped:
            entry = known.get(path.name)
            if entry and entry[0] == stamp:
                parsed[path.name] = entry
                result.append((path.name, stamp, None, entry[1]))
                continue
            text = next(texts)
            data, body = fmt.split_frontmatter(text)
            task, kept = dict(data=data, body=body, revision=revision(text)), None
            if time.time_ns() - stamp[0] > FRESH_NS:
                kept = pickle.dumps(task, pickle.HIGHEST_PROTOCOL)
                parsed[path.name] = (stamp, kept)
                task = None  # a cópia sai do guardado: a leitura inteira não fica duas vezes na memória
            result.append((path.name, stamp, task, kept))
        self._parsed = parsed  # troca única: o servidor lê em várias threads
        return result

    def list(self):
        """Todas as tarefas. Só relê o arquivo que mudou; cada chamada devolve cópias próprias."""
        return [task or pickle.loads(kept) for _, _, task, kept in self._read()]

    def view(self):
        """As tarefas de `list` numa cópia dividida por quem lê ao mesmo tempo. SÓ PARA LER: quem altera ou grava usa `list`.

        O card que não mudou é o mesmo objeto da leitura anterior, até `release`."""
        rows = self._read()
        with self._sharing:
            known, shared, result = self._shared, {}, []
            for name, stamp, task, kept in rows:
                entry = known.get(name)
                if not (kept and entry and entry[0] == stamp):
                    entry = (stamp, task or pickle.loads(kept))
                if kept:  # o recém-gravado pode mudar sem mudar a marca: não fica
                    shared[name] = entry
                result.append(entry[1])
            self._shared = shared
        return result

    def release(self):
        """Solta a cópia dividida; quem ainda a usa continua com a dele."""
        with self._sharing:
            self._shared = {}

    def exists(self, identifier):
        return self.path(identifier).is_file()

    def new_id(self, tipo, code=None, title=None):
        if tipo not in TIPOS:
            raise ValueError("Tipo inválido: " + str(tipo))
        if code is not None and tipo in ("demanda", "projeto", "especificacao"):
            base = tipo + "-" + slug(str(code), 32)
        elif tipo == "pergunta":
            base = "pergunta-" + datetime.datetime.now().strftime("%Y%m%d-%H%M")
        else:
            base = tipo + "-" + slug(title or tipo)
        candidate, counter = base, 2
        while self.exists(candidate):
            candidate, counter = "%s-%d" % (base, counter), counter + 1
        return candidate

    def normalize(self, data):
        data = {k: v for k, v in data.items() if v is not None and v != [] and v != ""}
        for key in ("projeto", "demanda"):
            if isinstance(data.get(key), int):
                data[key] = str(data[key])
        for key in ("issue", "refs"):
            if isinstance(data.get(key), str):
                data[key] = [data[key]]
        return data

    def check_final(self, data):
        """Valida como o `save` validaria, sem gravar: quem grava vários cards recusa tudo antes do primeiro."""
        data = self.normalize(dict(data))
        if data.get("coluna") not in self.column_ids("concluido"):
            data.pop("motivo_conclusao", None)  # o `save` retira os dois ao reabrir
            data.pop("repassada_para", None)
        self.validate(data)

    def validate(self, data):
        materials.validate(data)
        substeps.validate_card(data)
        if "documentos" in data or "documentos_desligados" in data:
            try:
                from . import doc_links  # só o card ligado ao Docs paga este import; o hook grava a cada mensagem
            except ImportError:  # sem a parte Docs, a ligação fica como está
                doc_links = None
            if doc_links:
                doc_links.validate(data.get("documentos", []))
                doc_links.validate(data.get("documentos_desligados", []))
        if "contexto_epico_decisao" in data and (data.get("nivel") != "epico"
                                                 or type(data["contexto_epico_decisao"]) is not bool):
            raise ValueError("A decisão de contexto deve ser um valor booleano em um épico")
        for key in ("memorias", "memorias_proposito"):
            if key not in data:
                continue
            from memory_runtime.padroes import ID
            identifiers = data[key]
            if (not isinstance(identifiers, list)
                    or any(not isinstance(item, str) or not ID.fullmatch(item) for item in identifiers)
                    or len(identifiers) != len(set(identifiers))):
                raise ValueError("Memórias precisam ser uma lista de IDs únicos")
        if "maquina" in data and (not isinstance(data["maquina"], str) or not re.fullmatch(r"[a-z0-9]+(?:-+[a-z0-9]+)*", data["maquina"])):
            raise ValueError("Identificador de máquina inválido")
        if not isinstance(data.get("id"), str):
            raise ValueError("Tarefa sem id")
        self.path(data["id"])
        if data.get("tipo") not in TIPOS:
            raise ValueError("Tipo inválido: %r" % (data.get("tipo"),))
        if not isinstance(data.get("titulo"), str) or not data["titulo"].strip():
            raise ValueError("Tarefa sem título")
        if data.get("coluna") not in self.column_ids():
            raise ValueError("Coluna inexistente no quadro: %r" % (data.get("coluna"),))
        reason = data.get("motivo_conclusao")
        recipient = data.get("repassada_para")
        if reason is not None and (reason not in MOTIVOS_CONCLUSAO or data["coluna"] not in self.column_ids("concluido")):
            raise ValueError("Motivo de conclusão exige uma coluna concluída e um motivo válido")
        if reason == "repassada":
            if not isinstance(recipient, str) or not recipient.strip():
                raise ValueError("Informe --repassada-para ao concluir como repassada")
        elif recipient is not None:
            raise ValueError("Destinatário só pode ser informado ao concluir como repassada")
        if "numero" in data and (not isinstance(data["numero"], int) or data["numero"] < 1):
            raise ValueError("`numero` precisa ser inteiro positivo")
        if "ordem" in data and not isinstance(data["ordem"], int):
            raise ValueError("`ordem` precisa ser inteiro")
        if "pessoal" in data and not isinstance(data["pessoal"], bool):
            raise ValueError("`pessoal` precisa ser true ou false")
        if "size" in data and (not isinstance(data["size"], int) or isinstance(data["size"], bool) or not 1 <= data["size"] <= 5):
            raise ValueError("`size` precisa ser inteiro de 1 a 5")
        if "prioridade" in data and (type(data["prioridade"]) is not int or not 1 <= data["prioridade"] <= 5):
            raise ValueError("`prioridade` precisa ser inteiro de 1 (mais urgente) a 5")
        if "assunto" in data and (not isinstance(data["assunto"], str) or not _ID.fullmatch(data["assunto"])):
            raise ValueError("Assunto precisa ser o id de um assunto cadastrado")
        if "frente_dona" in data and (not isinstance(data["frente_dona"], str) or not _ID.fullmatch(data["frente_dona"])):
            raise ValueError("`frente_dona` precisa ser o id de uma frente")
        if "fora_do_plano" in data and (not isinstance(data["fora_do_plano"], str) or not data["fora_do_plano"].strip()):
            raise ValueError("`fora_do_plano` precisa ser a versão ou depois")
        others = data.get("assuntos_secundarios", [])
        if not isinstance(others, list) or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in others):
            raise ValueError("Assuntos secundários precisam ser uma lista de ids de assuntos cadastrados")
        if "tipo_trabalho" in data and data["tipo_trabalho"] not in TIPOS_TRABALHO:
            raise ValueError("Tipo de trabalho inválido: %r; use %s" % (data["tipo_trabalho"], ", ".join(TIPOS_TRABALHO)))
        if "indicador" in data:
            from .indicators import CATALOG, NONE
            if data["indicador"] not in (*CATALOG, NONE):
                raise ValueError("Indicador precisa ser um destes: " + ", ".join((*CATALOG, NONE)))
        if "fatores_estimativa" in data:
            from .calibration import FACTORS
            factors = data["fatores_estimativa"]
            if not isinstance(factors, list) or any(factor not in FACTORS for factor in factors):
                raise ValueError("Fatores da estimativa inválidos")
        if "cobertura_estimativa" in data and data["cobertura_estimativa"] not in ("completa", "parcial"):
            raise ValueError("Cobertura da estimativa precisa ser completa ou parcial")
        if "motivo_estimativa" in data and not isinstance(data["motivo_estimativa"], str):
            raise ValueError("Motivo da estimativa precisa ser texto")
        if "size_manual" in data and not isinstance(data["size_manual"], bool):
            raise ValueError("`size_manual` precisa ser true ou false")
        if "rodada" in data and (not isinstance(data["rodada"], int) or isinstance(data["rodada"], bool) or data["rodada"] < 1):
            raise ValueError("`rodada` precisa ser inteiro a partir de 1")
        if "nivel" in data and data["nivel"] not in NIVEIS:
            raise ValueError("Nível inválido: %r; use %s" % (data["nivel"], ", ".join(NIVEIS)))
        for key in ("projeto", "demanda", "pai", "descricao", "relatorio_conclusao", "proximo_passo", "ficha", "aguardando", "sobre", "resposta", "criada", "atualizada"):
            if key in data and not isinstance(data[key], str):
                raise ValueError("`%s` precisa ser texto" % key)
        if "destinatario" in data or "enviada_em" in data:
            if data["tipo"] != "pergunta":
                raise ValueError("Destinatário e data de envio só se aplicam a perguntas")
            recipient = data.get("destinatario", "Você")
            if not isinstance(recipient, str) or not recipient.strip() or len(recipient) > 160 or any(ord(ch) < 32 for ch in recipient):
                raise ValueError("Destinatário da pergunta inválido")
        for key in ("prazo", "aguardando_desde", "enviada_em"):
            if key in data:
                if not isinstance(data[key], str) or not _DATE.fullmatch(data[key]):
                    raise ValueError("`%s` precisa estar em AAAA-MM-DD" % key)
                datetime.date.fromisoformat(data[key])
        if len(data.get("issue", [])) > 1:
            raise ValueError("Uma issue por tarefa: %s tem %s; crie uma tarefa para cada issue (task add --tipo issue --pai %s) "
                             "ou rode task dividir-issues" % (data.get("id"), ", ".join(data["issue"]), data.get("id")))
        from .gitea import parse_issue
        for item in data.get("issue", []):
            if not isinstance(item, str) or not (_ISSUE.fullmatch(item) or parse_issue(item)):
                raise ValueError("Issue inválida, use dono/repositório#numero: %r" % (item,))
        if "dependencias" in data:
            refs = data["dependencias"]
            if not isinstance(refs, list) or any(not isinstance(ref, str) or not _ID.fullmatch(ref) for ref in refs):
                raise ValueError("Dependências precisam ser uma lista de ids de tarefas")
            if len(set(refs)) != len(refs):
                raise ValueError("Dependência repetida")
        for item in data.get("refs", []):
            if not isinstance(item, str) or item.split(":", 1)[0] not in REF_PREFIXES or ":" not in item:
                raise ValueError("Referência inválida, use %s:<alvo>: %r" % ("|".join(REF_PREFIXES), item))
        if "sobre" in data:
            self.path(data["sobre"])

    def render(self, data, body=""):
        return fmt.join_frontmatter(data, body, ORDER)

    def refuse_terms(self, data, text, current=None):
        """Recusa o card que cita termo confidencial, no arquivo pronto (`text`) ou em algum campo.

        Com a lista ilegível, passa só a mudança sem texto novo em relação a `current`, o arquivo de antes."""
        def values(value):
            if isinstance(value, dict):
                for item in value.values():
                    yield from values(item)
            elif isinstance(value, list):
                for item in value:
                    yield from values(item)
            elif isinstance(value, str):
                yield value

        if current and self.terms and unread(self.terms):
            (old, before), after = fmt.split_frontmatter(current), fmt.split_frontmatter(text)[1]
            free = lambda card: set(values({key: value for key, value in card.items() if key not in NOT_TEXT}))
            if free(data) <= free(old) and set(after.splitlines()) <= set(before.splitlines()):
                return
        hits = find_terms("\n".join((text, *values(data))), self.terms)
        if hits:
            raise ValueError("Texto com termo confidencial (%s); mova para o complemento confidencial"
                             % ", ".join(hits))

    def save(self, data, body="", expected_revision=None, touch=True):
        """Grava a tarefa. Sem `expected_revision`, a tarefa precisa ser nova.

        `touch=False` preserva `atualizada`: para ajustes que não são alteração do conteúdo, como a numeração.
        """
        data = self.normalize(dict(data))
        with self.lock():
            path = self.path(data.get("id"))
            current = path.read_text(encoding="utf-8") if path.exists() else None
            if current is None and expected_revision is not None:
                raise Conflict("Tarefa removida depois da leitura: " + data["id"])
            if current is not None and expected_revision is None:
                raise Conflict("Tarefa já existe: " + data["id"])
            if current is not None and revision(current) != expected_revision:
                raise Conflict("Tarefa mudou depois da leitura; recarregue antes de gravar: " + data["id"])
            stamp = now()
            if current is None:
                data.setdefault("criada", stamp)
                data.setdefault("numero", self.next_number())
            else:
                data["criada"] = fmt.split_frontmatter(current)[0].get("criada", data.get("criada", stamp))
            previous = fmt.split_frontmatter(current)[0] if current else {}
            data["atualizada"] = stamp if touch or not previous.get("atualizada") else previous["atualizada"]
            completed = self.column_ids("concluido")
            if data.get("coluna") in completed and previous.get("coluna") not in completed:
                data.setdefault("motivo_conclusao", "entregue")
            elif data.get("coluna") not in completed and previous.get("coluna") in completed:
                data.pop("motivo_conclusao", None)
                data.pop("repassada_para", None)
            # Espera: a data nasce quando o texto aparece ou muda e some junto com ele.
            if not data.get("aguardando") or data.get("coluna") in self.column_ids("validacao"):
                data.pop("aguardando", None)
                data.pop("aguardando_desde", None)
                data.pop("aguardando_em", None)
                data.pop("aguardando_pergunta", None)
            elif data["aguardando"] != previous.get("aguardando") or not data.get("aguardando_desde"):
                data["aguardando_desde"], data["aguardando_em"] = stamp[:10], stamp
                if data.get("aguardando_pergunta") == previous.get("aguardando_pergunta"):
                    data.pop("aguardando_pergunta", None)
            if previous and data.get("coluna") != previous.get("coluna"):
                data.pop("interrompido", None)  # o card andou: o trabalho parado deixou de valer
            promotion = None
            if any(data.get(key) != previous.get(key) for key in ("pai", "nivel", "tipo")):
                index = {t["data"]["id"]: t["data"] for t in self.list()}
                index[data["id"]] = data
                infer_level(data, index)
                promotion = promote_story_parent(data, index)
                affected = {data["id"], *(promotion or {})}
                check_tree(index, affected | {i for i, d in index.items() if d.get("pai") in affected})
            from .description import validate_title
            validate_title(data, previous)
            self.validate(data)
            text = self.render(data, body)
            self.refuse_terms(data, text, current)
            from .calibration import record_estimate
            record_estimate(self, data, previous, stamp)
            # A revisão devolvida é a do arquivo relido, que só tem \n.
            text = self.render(data, body).replace("\r\n", "\n").replace("\r", "\n")
            if promotion:
                from .commands import _append_log
                originals = {}
                try:
                    for identifier, level in promotion.items():
                        item = self.get(identifier)
                        updated = dict(item["data"], nivel=level, atualizada=stamp)
                        note = ("Promovida a épico ao receber uma história filha." if level == "epico"
                                else "Promovida a história para manter o vínculo direto com o novo épico.")
                        updated_body = _append_log(item["body"], note)
                        related_path = self.path(identifier)
                        originals[related_path] = related_path.read_text(encoding="utf-8")
                        atomic_write(related_path, self.render(updated, updated_body))
                    atomic_write(path, text)
                except OSError:
                    for related_path, original in reversed(list(originals.items())):
                        atomic_write(related_path, original)
                    raise
            else:
                atomic_write(path, text)
            return revision(text)
