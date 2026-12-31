"""Tela Documentos: lista, página e busca do Docs desta máquina, só para leitura (#974).

A tela recebe a lista sem o texto, e o texto só da página aberta. Vale somente o `.md` que `_files` encontra dentro da
pasta do Docs: o caminho pedido é procurado nessa lista e nunca vira caminho do disco por conta própria.

Com o computador frio, abrir centenas de arquivos leva segundos. O que a lista usa de cada página fica em `local/telas` dos
dados do Tasks, fora do Git, e só o arquivo que mudou é aberto de novo. O texto não é guardado. A página que cita um termo de
`tasks.documentos_ocultos` ou da regra da empresa também não: ela é lida de novo a cada servidor.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

import yabook_docs
from yabook_docs import FENCE, blank
from . import card_docs, company, tree
from .precommit_hook import find_terms
from .store import _patient
try:
    from . import fronts
except ImportError:  # plugins separados: sem a parte de Agentes, as áreas saem sem cor
    fronts = None

MAX_BYTES = 2_000_000
MAX_QUERY = 200
MAX_WORDS = 12
SHOWN = 12  # resultados em cada parte da busca
EXCERPT = 130
RECHECK = 30  # segundos: código novo de card da empresa também sai do guardado, sem ler o quadro a cada pedido
MAX_ITEM = 280
ASKS = re.compile(r"""\?[?!)\]"'”’»]*(?:\s|\(?@\d|$)""")  # fim de frase com "?"; o de um endereço (`x?a=1`) não conta
MAX_SUMMARY = 150  # duas linhas na tela
MAX_TITLE = 120
MAX_GROUP = 40
MAX_KIND = 30  # tipo e situação: uma palavra ou duas
MAX_NOTE = 280
INDEX = "docs/indice-da-tela.json"  # opcional: {"paginas": [{"caminho", mais os campos de FIELDS, todos opcionais}]}
FIELDS = dict(grupo="grupo", resumo="resumo", nome="titulo", tipo="tipo", situacao="situacao", nota="nota", substituido_por="substituido_por")
AREAS = dict(aprender="Para aprender", desenvolvimento="Projetos", organizacao="Organização")  # pasta com outro nome na tela
PAST = "passado"  # na busca, vem depois de tudo o que vale
RECORDS = "registros"  # registro com data guarda o que valia no dia; o ponto em aberto de lá já não conta
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$", re.M)
OPEN = re.compile(r"(?:\d+(?:\.\d+)*[.)]?\s+)?(?:em aberto|falta decidir)\b")
PLANNING = re.compile(r"(?:^|[^a-z])(?:planos?|rascunhos?)(?:$|[^a-z])")
ITEM = re.compile(r"[-*+][ \t]+|\d+[.)][ \t]+")
# Sobre o texto sem acento. O item resolvido se anuncia no começo ou com "— decidido:"; a seção, em qualquer ponto do nome.
SETTLED = re.compile(r"\[x\]|~~|\W*✅|\W*(?:decidid[oa]s?|resolvid[oa]s?|nenhum|nenhuma|nada)\b|.*[—–-]\W*decidid[oa]s?\W*:", re.S)
DECIDED = re.compile(r"(?<!nao )\bdecidid[oa]s?\b")
COMMENT = re.compile(r"<!--.*?-->", re.S)
ACCENT = re.compile("[\u0300-\u036f]+")
LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
SMALL = set("a o e as os de do da dos das em no na nos nas um uma ao para por com que".split())

_asked = set()  # pastas que a tela já pediu: o preparo de `prepare` não tira o que está em uso
_cache, _lock = {}, threading.Lock()  # {pasta: dict(paginas={caminho: (chave, dados)}, head=..., datas=...)}


def _simple(text):
    return ACCENT.sub("", unicodedata.normalize("NFD", text)).lower()


def _plain(text):
    text = re.sub(r"[*`]|(?<!\w)__|__(?!\w)", "", LINK.sub(r"\1", text))
    return " ".join(text.split())


def _files(root):
    """{caminho: (alteração, tamanho)} dos `.md`, sem pasta começada com ponto nem atalho que leve para fora."""
    found, pending = {}, [(str(root), "")]
    while pending:
        folder, prefix = pending.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            name = prefix + entry.name
            try:
                if entry.is_dir():
                    # Pasta ligada (link ou junção do Windows) não é seguida, nem para dentro: poderia repetir ou dar volta.
                    if os.path.normcase(os.path.realpath(entry.path)) == os.path.normcase(entry.path):
                        pending.append((entry.path, name + "/"))
                elif entry.name.lower().endswith(".md") and _inside(root, entry):
                    stat = entry.stat()
                    found[name] = (stat.st_mtime_ns, stat.st_size)
            except OSError:  # apagado durante a leitura ou atalho quebrado
                continue
    return found


def _inside(root, entry):
    if not entry.is_symlink():
        return entry.is_file()
    target = Path(os.path.realpath(entry.path))
    if not target.is_relative_to(root) or not target.is_file():
        return False
    parts = target.relative_to(root).parts
    return target.suffix.lower() == ".md" and not any(part.startswith(".") for part in parts)


def _title(name, text):
    found = next((match for match in HEADING.finditer(FENCE.sub(blank, text)) if len(match.group(1)) == 1), None)
    return _plain(found.group(2)) if found else Path(name).stem.replace("-", " ").capitalize()


def _short(text, size):
    if len(text) <= size:
        return text
    return text[:size].rsplit(" ", 1)[0].rstrip(" ,;:—–-") + "…"


def summary(text):
    """Primeira frase de texto corrido da página, sem Markdown e sem corte; sem ela, o primeiro item de lista."""
    text = COMMENT.sub(" ", FENCE.sub(blank, re.sub(r"\A---\n.*?\n---\n", "", text.replace("\r\n", "\n"), flags=re.S)))
    item = ""
    for block in re.split(r"\n\s*\n", HEADING.sub("\n", text)):
        value = block.strip()
        if not value or value[0] in "|>" or re.match(r"(?:[-*_]\s*){3,}$", value):
            continue
        listed = ITEM.match(value)
        value = _plain(re.sub(r"<[^>]*>", " ", re.split(r"\n(?=\s*(?:[-*+]|\d+[.)]) )", value[listed.end():] if listed else value)[0]))
        if not re.search(r"[^\W\d_]{2}", value):
            continue
        value = re.split(r"(?<=[.!?])\s+(?=[^\W\d_a-zà-ÿ])", value)[0]
        if not listed:
            return value
        item = item or value
    return item


def open_items(name, title, text):
    """Itens das seções "Em aberto" e "Falta decidir" de um plano ou rascunho, sem corte: [dict(secao, texto)]."""
    if RECORDS in name.split("/")[:-1] or not PLANNING.search(_simple("%s %s" % (name, title))):
        return []
    items, section, level, muted = [], None, 0, 0  # muted: nível do título já decidido
    for line in COMMENT.sub(blank, FENCE.sub(blank, text)).split("\n"):
        heading = HEADING.match(line)
        if heading:
            depth, label = len(heading.group(1)), _plain(heading.group(2))
            if muted and depth <= muted:
                muted = 0
            if OPEN.match(_simple(label)):
                section, level = label, depth
            elif section and depth <= level:
                section = None
            if section and not muted and DECIDED.search(_simple(label)):
                muted = depth
            continue
        if not section or muted:
            continue
        if found := ITEM.match(line):
            items.append(dict(secao=section, linhas=[line[found.end():]]))
        elif line[:1] in (" ", "\t") and line.strip() and items and items[-1]["secao"] == section \
                and not ITEM.match(line.strip()):
            items[-1]["linhas"].append(line)
    result = []
    for item in items:
        raw = " ".join(item["linhas"]).strip()
        value = _plain(re.sub(r"^\[ \]\s*", "", raw))
        if value and not SETTLED.match(_simple(re.sub(r"^\[ \]\s*", "", raw))):
            result.append(dict(secao=item["secao"], texto=value))
    return result


def _parse(name, text):
    title = _title(name, text)
    return dict(titulo=title, resumo=summary(text), pendentes=open_items(name, title, text), busca_titulo=_simple(title), texto=text, busca_texto=_simple(text))


def _complete(saved, root, name, key, data):
    """Põe o texto na página que veio do guardado. O título, o resumo e os itens saem dele: o arquivo pode ter sido
    trocado por outro com a mesma data e o mesmo tamanho."""
    fresh = _parse(name, _read(root, name, key[1]))
    if any(fresh[field] != data[field] for field in ("titulo", "resumo", "pendentes")):
        saved["gravado"] = None  # o próximo pedido regrava
    data.update(fresh)


def _read(root, name, size):
    return (root / name).read_text(encoding="utf-8-sig", errors="replace") if size <= MAX_BYTES else ""


def _git(root):
    run = card_docs._git(root)

    def quiet(*args):
        try:
            return run(*args)
        except OSError:  # computador sem Git: valem as datas dos arquivos
            return subprocess.CompletedProcess(args, 127, "", "")
    return quiet


def _head(root, git):
    """Commit atual, lido dos arquivos do Git: abrir um processo a cada pedido pesa segundos com o computador ocupado."""
    try:
        value = (root / ".git/HEAD").read_text(encoding="utf-8").strip()
        if value.startswith("ref: "):
            name = value[5:]
            loose = root / ".git" / name
            packed = root / ".git/packed-refs"
            value = loose.read_text(encoding="utf-8").strip() if loose.is_file() else \
                next((line.split(" ")[0] for line in packed.read_text(encoding="utf-8").splitlines() if line.endswith(" " + name)), "")
        if re.fullmatch(r"[0-9a-f]{40,64}", value):
            return value
    except (OSError, ValueError):
        pass
    head = git("rev-parse", "HEAD")  # worktree, pasta dentro de outro repositório ou formato novo
    return head.stdout.strip() if not head.returncode else None


def _history(root, git, saved):
    """Guarda HEAD e {caminho: (primeiro, último commit)} em segundos. Só relê quando o HEAD muda; falha não é guardada."""
    head = _head(root, git)
    if not head or head == saved.get("head"):
        return
    log = git("log", "--format=>%ct", "--name-only", "--no-renames", "--relative")
    if log.returncode:
        return
    dates, moment = {}, 0
    for line in log.stdout.splitlines():
        if re.fullmatch(r">\d+", line):
            moment = int(line[1:])
        elif line:
            dates[line] = (moment, dates[line][1] if line in dates else moment)
    saved["head"], saved["datas"] = head, {_code(name): value for name, value in dates.items()}


def _code(name):
    """O caminho resumido: o guardado tem a data de toda página, e o nome da escondida não pode ir junto."""
    return hashlib.sha256(name.encode("utf-8", "replace")).hexdigest()[:20]


def _text(value):
    """Texto de um campo escrito à mão, sem Markdown; o que não for texto vira vazio, e \\ud800 solto não vira resposta."""
    return _plain(value.encode("utf-8", "ignore").decode("utf-8")) if isinstance(value, str) else ""


def _path(value):
    """Caminho do índice sem mexer nas letras: `_plain` tiraria o `__` de um nome de arquivo."""
    return value.strip() if isinstance(value, str) else ""


def _index(root, saved):
    """{caminho: campos de FIELDS}, sem corte, do arquivo opcional do Docs. Ausente ou malformado, valem as regras da tela."""
    path = root / INDEX
    try:
        stat = path.stat()
        key = (stat.st_mtime_ns, stat.st_size)
        if saved.get("indice_de") != key:
            saved["indice_de"], saved["indice"] = key, {}
            if stat.st_size <= MAX_BYTES and Path(os.path.realpath(path)).is_relative_to(root):
                entries = json.loads(path.read_text(encoding="utf-8-sig"))["paginas"]
                saved["indice"] = {entry["caminho"]: {**{field: _text(entry.get(key)) for field, key in FIELDS.items()},
                                                      "substituido_por": _path(entry.get("substituido_por"))}
                                   for entry in entries if isinstance(entry, dict) and isinstance(entry.get("caminho"), str)}
        return saved["indice"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}


def _edited(git, saved, files):
    """Páginas com edição que ainda não entrou em commit. Só pergunta ao Git quando um arquivo ou o HEAD muda."""
    key = [saved.get("head"), hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()]
    if saved.get("head") and saved.get("editadas_de") != key:
        diff = git("--no-optional-locks", "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", "--relative", "HEAD")
        if diff.returncode:
            return set()
        saved["editadas_de"], saved["editadas"] = key, {_code(name) for name in diff.stdout.split("\0") if name}
    return saved.get("editadas") or set()


def _stamp(root):
    """Muda com a pasta e com as regras de leitura: o guardado por outra versão do programa não vale."""
    return hashlib.sha256(b"\0".join([str(root).encode(), Path(__file__).read_bytes(), Path(yabook_docs.__file__).read_bytes()])).hexdigest()


def _kept(store):
    return store.root / "local" / "telas" / "documentos.json"


def _recall(store, root):
    """O guardado da última vez. De outra versão ou estragado, é apagado, e tudo é lido de novo."""
    _forget(store, "documentos.*.tmp")  # sobra de uma gravação interrompida
    try:
        data = json.loads(_kept(store).read_text(encoding="utf-8"))
        if data["marca"] == _stamp(root):
            pages = {name: (tuple(key), {**{field: str(page[field]) for field in ("titulo", "resumo")}, "busca_titulo": _simple(page["titulo"]), "grande": bool(page["grande"]),
                                         "pendentes": [dict(secao=str(item["secao"]), texto=str(item["texto"])) for item in page["pendentes"]]})
                     for name, (key, page) in data["paginas"].items()}
            return dict(paginas=pages, head=data["head"], datas={code: (int(first), int(last)) for code, (first, last) in data["datas"].items()},
                        editadas_de=data["editadas_de"], editadas=set(data["editadas"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
    _forget(store)
    return dict(paginas={})


def _forget(store, names="documentos.*"):
    for path in _kept(store).parent.glob(names):
        try:
            _patient(lambda: path.unlink(missing_ok=True))
        except OSError as error:
            print("tela documentos: %s" % error, file=sys.stderr, flush=True)


def _private(store, cfg):
    """O que não vai para o disco: os termos escondidos e os da regra da empresa, com os códigos dos cards dela."""
    hidden = cfg.get("documentos_ocultos")
    rule = company.Company(tree.index_of(store.view()), store.terms, cfg.get("machine"))
    return Restricted(dict(documentos_ocultos=[*(hidden if isinstance(hidden, list) else []), *rule.terms]))


def _keep(store, root, cfg, saved, index):
    """Grava só quando algo muda. Termo novo tira do guardado a página que já estava nele."""
    key = ({name: key for name, (key, _) in saved["paginas"].items()}, saved.get("head"), saved.get("editadas_de"), saved.get("indice_de"),
           json.dumps([cfg.get("documentos_ocultos"), sorted(store.terms or ()), cfg.get("machine")], default=str))
    if saved.get("gravado") == key and time.monotonic() - saved["conferido"] < RECHECK:
        return
    try:
        private = _private(store, cfg)
    except Exception as error:  # um card estragado não derruba a tela; sem saber o que esconder, nada fica no disco
        print("tela documentos: %s" % error, file=sys.stderr, flush=True)
        saved["gravado"], saved["conferido"] = key, time.monotonic()
        return _forget(store)
    pages = {name: (key, {field: page[field] for field in ("titulo", "resumo", "pendentes", "grande")}) for name, (key, page) in saved["paginas"].items()
             if not private.match(name.replace("/", "\n"), page["titulo"], page["resumo"], index.get(name, {}).get("nome", ""),
                                  *(value for item in page["pendentes"] for value in (item["secao"], item["texto"])))}
    text = json.dumps(dict(marca=_stamp(root), head=saved.get("head"), datas=saved.get("datas") or {}, editadas_de=saved.get("editadas_de"),
                           editadas=sorted(saved.get("editadas") or ()), paginas=pages), ensure_ascii=False)
    path = _kept(store)
    try:
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".%d.tmp" % os.getpid())
            temporary.write_text(text, encoding="utf-8", newline="")
            _patient(lambda: temporary.replace(path))
        saved["gravado"], saved["conferido"] = key, time.monotonic()
    except (OSError, ValueError):  # o anterior pode ter o que agora é escondido: sem conseguir trocar, sai
        _forget(store)


def _load(root, store, cfg, texts=()):
    """{caminho: dados} e {caminho: (criada, alterada)}, relendo só o arquivo que mudou.

    `texts`: páginas que precisam do texto; None são todas. Sem ele, a página que veio do guardado sai sem `texto`."""
    with _lock:
        saved = _cache.get(str(root))
        if saved is None:
            saved = _cache[str(root)] = _recall(store, root)
        files, pages = _files(root), {}
        for name, key in files.items():
            old = saved["paginas"].get(name)
            try:
                if not old or old[0] != key:
                    old = (key, dict(_parse(name, _read(root, name, key[1])), grande=key[1] > MAX_BYTES))
                elif "texto" not in old[1] and (texts is None or name in texts):
                    _complete(saved, root, name, key, old[1])
            except OSError:
                continue
            pages[name] = old
        saved["paginas"] = pages
        git = _git(root)
        _history(root, git, saved)
        commits, edited, dates = saved.get("datas") or {}, _edited(git, saved, files), {}
        index = _index(root, saved)
        _keep(store, root, cfg, saved, index)
        for name, (key, _) in pages.items():  # sem commit, ou com edição depois dele, vale a data do arquivo
            written = key[0] // 10**9
            first, last = commits.get(_code(name)) or (written, written)
            # O arquivo gravado antes do commit guarda a hora da mudança: o commit do texto já lido não o torna novo.
            dates[name] = (first, written if _code(name) in edited else min(last, written))
        return {name: {**data, **dict.fromkeys(FIELDS, ""), "resumo": data["resumo"], **{key: value for key, value in index.get(name, {}).items() if value}}
                for name, (_, data) in pages.items()}, dates


def _texts_behind(root):
    """Lê os textos que faltam para a busca, um por vez, sem segurar quem pede a lista ou uma página."""
    saved = _cache.get(str(root))
    if not saved or saved.get("lendo") or all("texto" in data for _, data in saved["paginas"].values()):
        return
    saved["lendo"] = True

    def run():
        try:
            for name, (key, data) in list(saved["paginas"].items()):
                with _lock:
                    if "texto" not in data:
                        try:
                            _complete(saved, root, name, key, data)
                        except OSError:  # apagado no meio: a próxima lista já não o traz
                            continue
        finally:
            saved["lendo"] = False
    threading.Thread(target=run, daemon=True).start()


def prepare(store, cfg):
    """Ao ligar o quadro: deixa em dia o guardado da lista, para a tela abrir na hora. Nada fica na memória."""
    root = card_docs.root_of(cfg)
    if not root:
        return _forget(store)
    root = Path(os.path.realpath(root))
    _load(root, store, cfg)
    with _lock:
        if str(root) not in _asked:
            _cache.pop(str(root), None)


class Restricted:
    """O que não aparece neste PC: área e título com termo de `tasks.documentos_ocultos`. Só exibição."""

    def __init__(self, cfg):
        self.cfg = cfg
        hidden = cfg.get("documentos_ocultos")  # escrita à mão: o que não for texto numa lista é ignorado
        hidden = [term for term in hidden if isinstance(term, str)] if isinstance(hidden, list) else []
        self.terms = [form for term in hidden for form in self._forms(term)]
        # Uma busca só, por palavra inteira: com centenas de termos, um texto grande levava segundos.
        self.pattern = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(map(re.escape, self.terms)))

    @staticmethod
    def _forms(term):
        term = " ".join(re.sub(r"[-_]+", " ", _simple(term)).split())
        return {term, term.replace(" ", "")} - {""}

    def match(self, *texts):
        return bool(self.terms) and bool(self.pattern.search(re.sub(r"[-_]+", " ", _simple("\n".join(texts)))))

    def area(self, name):
        return "/" in name and self.match(name.split("/")[0])

    def clean(self, text, size):
        """O texto cortado, ou nada. O termo é procurado no texto inteiro: depois do corte, sobraria um pedaço dele na tela."""
        return "" if self.match(text) else _short(text, size)

    def page(self, name, data):
        return self.match(name.replace("/", "\n"), data["titulo"], data["nome"])


def _visible(root, store, restricted, texts=()):
    """Páginas da lista. A que só tem o termo no título ou no nome fica fora daqui, mas abre pelo endereço."""
    pages, dates = _load(root, store, restricted.cfg, texts)
    return {name: data for name, data in pages.items() if not restricted.page(name, data)}, dates


def listing(store, root, restricted):
    pages, dates = _visible(root, store, restricted)
    clean = restricted.clean

    def extra(data):  # só o que a página tem
        found = dict(tipo=clean(data["tipo"], MAX_KIND), situacao=clean(data["situacao"], MAX_KIND), nota=clean(data["nota"], MAX_NOTE),
                     # Só leva a uma página da lista: a escondida e a que sumiu não deixam nem o caminho.
                     substituido_por=data["substituido_por"] if data["substituido_por"] in pages else "")
        return {field: value for field, value in found.items() if value}

    groups = {}  # {área: grupos na ordem do índice do Docs}; o mesmo nome pode ter outro lugar em outra área
    for name in _cache[str(root)].get("indice") or {}:
        if name in pages and (group := clean(pages[name]["grupo"], MAX_GROUP)):
            own = groups.setdefault(name.split("/")[0] if "/" in name else "", [])
            if group not in own:
                own.append(group)
    return dict(
        ligado=True,
        paginas=[dict(caminho=name, titulo=data["titulo"], nome=_short(data["nome"], MAX_TITLE), alterada=dates[name][1],
                      resumo=clean(data["resumo"], MAX_SUMMARY), grupo=clean(data["grupo"], MAX_GROUP), **extra(data))
                 for name, data in sorted(pages.items())],
        grupos=groups,
        pendentes=[dict(item, texto=_short(item["texto"], MAX_ITEM), caminho=name, **({"pergunta": True} if ASKS.search(item["texto"]) else {})) for name, data in sorted(pages.items()) for item in data["pendentes"]
                   if not restricted.match(item["secao"], item["texto"])],
        frentes={name: data for item, data in _fronts(store, root, restricted) for name in fronts.names(item) if not restricted.match(name)},
    )


def _fronts(store, root, restricted):
    """[(frente, rosto com a chave e, quando há, a frase dela)] do que aparece neste PC. A frase é a de `docs/frentes.json`, como no Mapa.

    A ordem também é a do arquivo; frente que não está nele vem depois, pelo nome."""
    if not fronts:
        return []
    try:
        said = {name: _text(text) for name, text in fronts.purposes(root).items()}
    except RecursionError:  # arquivo torto demais para o leitor de JSON
        said = {}
    places, found = {name: place for place, name in enumerate(said)}, []
    place = lambda item: (min((places[name] for name in fronts.names(item) if name in places), default=len(places)), _simple(item["nome"]))
    for item in sorted(fronts.listing(store), key=place):
        if restricted.match(item["id"], item["nome"]):
            continue
        text = next((said[name] for name in fronts.names(item) if said.get(name)), "")
        hidden = restricted.match(text) or find_terms(text, store.terms)
        found.append((item, dict(fronts.face(item), id=item["id"], **({"frase": _short(text, MAX_SUMMARY)} if text and not hidden else {}))))
    return found


def page(store, root, name, restricted):
    parts = name.split("/") if isinstance(name, str) else [""]
    if any(part.startswith(".") or not part for part in parts) or re.search(r"[\\:\0]", name) or not name.lower().endswith(".md"):
        raise ValueError("Página inválida")
    pages, dates = _load(root, store, restricted.cfg, (name,))
    if name not in pages or restricted.area(name):  # a mesma resposta: não conta que a página existe
        raise KeyError("Página não encontrada")
    text = pages[name]["texto"]
    # Páginas fora da lista que este texto cita, para o link dele continuar abrindo.
    cited = [other for other, data in pages.items() if restricted.page(other, data) and not restricted.area(other) and other.split("/")[-1] in text]
    return dict(caminho=name, titulo=pages[name]["titulo"], nome=_short(pages[name]["nome"], MAX_TITLE), texto=text, alterada=dates[name][1], grande=pages[name]["grande"], fora_da_lista=cited)


def _word(word):
    return re.compile(r"(?<![^\W_])" + re.escape(word))


def _excerpt(text, rules, restricted):
    """Linha com mais palavras da busca, com a seção dela. Com termo oculto em qualquer ponto da linha, nada."""
    section, best = "", None
    for line in COMMENT.sub(blank, text).split("\n"):
        if heading := HEADING.match(line):
            section = _plain(heading.group(2))
            continue
        if not any(rule.search(_simple(line)) for rule in rules):
            continue
        value = " ".join(re.sub(r"^\s*[-+]\s|[*`#>|_]+", " ", LINK.sub(r"\1", line)).split())
        count = sum(bool(rule.search(_simple(value))) for rule in rules)
        if count and (not best or count > best[0]):
            best = (count, value, section)
    if not best:
        return None
    _, value, section = best
    if restricted.match(section, value):
        return None
    # NFC: uma letra acentuada conta um caractere só, e a posição achada sem acento vale no texto original.
    value = unicodedata.normalize("NFC", value)
    first = min(found.start() for rule in rules if (found := rule.search(_simple(value))))
    start = value.rfind(" ", 0, first - 30) + 1 if first > 40 else 0
    cut = value[start:start + EXCERPT]
    return dict(secao=section, texto=("…" if start else "") + cut + ("…" if len(value) > start + EXCERPT else ""))


def search(store, root, query, restricted):
    """Todas as palavras, sem acento, em qualquer ordem e do começo da palavra; "do", "para" e afins não contam.

    Olha título, resumo, assunto, frente, tipo e texto. `perto`: todas estão fora do texto, e a tela mostra o resumo no lugar
    do trecho. Campo com termo oculto não é procurado: achar por ele contaria que o termo está lá."""
    everything = _simple(query[:MAX_QUERY]).split()[:MAX_WORDS]
    words = [word for word in everything if word not in SMALL] or everything
    if not words:
        return dict(palavras=[], titulo=dict(total=0, itens=[]), texto=dict(total=0, itens=[]))
    rules, phrase, found = [_word(word) for word in words], " ".join(everything), []
    pages, dates = _visible(root, store, restricted, None)
    owners = {}  # {pasta: nomes da frente}
    for item, _ in _fronts(store, root, restricted):
        for name in filter(lambda name: not restricted.match(name), fronts.names(item)):
            owners.setdefault(name, []).append(item["nome"])
    for name, data in pages.items():
        title, text, area = _simple(data["nome"]) or data["busca_titulo"], data["busca_texto"], name.split("/")[0] if "/" in name else ""
        fields = [data["resumo"], data["grupo"], data["tipo"], area.replace("-", " "), AREAS.get(area, ""), *owners.get(area, ())]
        near = _simple("\n".join([title, *(field for field in fields if not restricted.match(field))]))
        hits, close = [bool(rule.search(title)) for rule in rules], [bool(rule.search(near)) for rule in rules]
        if not all(hit or rule.search(text) for hit, rule in zip(close, rules)):
            continue
        score = 10000 if title == phrase else 5000 if title.startswith(phrase) else 3000 if phrase in title else 0
        score += 100 * sum(hits) + 80 * all(close) + 60 * (phrase in text) - 50 * (RECORDS in name.split("/")[:-1]) - len(title) / 10
        found.append((_simple(data["situacao"]) == PAST, -score, -dates[name][1], name, all(hits), close))
    found.sort()

    def item(name, close):
        away = [rule for rule, hit in zip(rules, close) if not hit]  # o trecho mostra a palavra que só está no texto
        return dict(caminho=name, trecho=_excerpt(pages[name]["texto"], away or rules, restricted), perto=not away)

    def part(in_title):
        shown = [(name, close) for _, _, _, name, hit, close in found if hit == in_title]
        return dict(total=len(shown), itens=[item(name, close) for name, close in shown[:SHOWN]])
    return dict(palavras=words, titulo=part(True), texto=part(False))


def answer(store, cfg, path, query):
    """Resposta das rotas `/api/docs`, `/api/docs/pagina` e `/api/docs/busca`."""
    root = card_docs.root_of(cfg)
    if not root:
        return dict(ligado=False)
    root, restricted = Path(os.path.realpath(root)), Restricted(cfg)
    _asked.add(str(root))
    if path == "/api/docs":
        result = listing(store, root, restricted)
        _texts_behind(root)
        return result
    if path == "/api/docs/pagina":
        return page(store, root, query.get("caminho", ""), restricted)
    if path == "/api/docs/busca":
        return search(store, root, query.get("q", ""), restricted)
    raise KeyError("Não encontrado")
