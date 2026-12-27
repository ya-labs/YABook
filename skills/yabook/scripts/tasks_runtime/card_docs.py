"""Aba Documentos do card: abre as páginas do Docs ligadas a ele e guarda arquivos novos lá (#967).

O arquivo é gravado e ligado ao card antes do envio: sem rede ou com conflito ele continua nesta máquina, e a aba
mostra que falta enviar. Outros chats escrevem na mesma pasta do Docs, então o commit leva só o que esta aba gravou
e nada do que estiver aberto é trocado.
"""
import contextlib
import hashlib
import os
import re
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path

from memory_runtime.file_lock import file_lock
import yabook_docs
from . import doc_links, doc_transfer, materials, processes, subjects, tree
from .commands import Tasks
from .front_plan import _folders, docs_root

TIMEOUT = 60
LOCK_WAIT = 90


def root_of(cfg):
    """Pasta do Docs desta máquina, ou None. Sem `plano` na configuração recebida, nem procura."""
    if "plano" not in cfg:
        return None
    try:
        return docs_root(cfg["plano"] or {})
    except ValueError:
        return None


def _git(root):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true", GCM_INTERACTIVE="never")

    def run(*args):
        try:
            return processes.run(["git", "-c", "core.quotepath=off", "--literal-pathspecs", *args], cwd=root, env=env, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(args, 1, "", "o Git não respondeu em %d segundos" % TIMEOUT)
    return run


class DocsBusy(ValueError):
    """Outro programa está gravando na pasta do Docs."""


@contextlib.contextmanager
def docs_lock(root, timeout):
    """Uma gravação por vez na pasta do Docs, entre o quadro e os PCs iguais. O `git commit` direto não conhece esta trava."""
    path = Path(root) / _git(root)("rev-parse", "--git-path", "yabook.lock").stdout.strip()
    with path.open("a+", encoding="utf-8") as stream, contextlib.ExitStack() as stack:
        try:
            stack.enter_context(file_lock(stream, timeout=timeout))
        except BlockingIOError:
            raise DocsBusy("Docs em uso por outra gravação; tente de novo em instantes") from None
        yield


def _reason(result):
    lines = [line.strip() for line in (result.stderr or result.stdout).splitlines() if line.strip()]
    line = next((line for line in lines if re.match(r"(?:fatal|error): ", line)), lines[0] if lines else "sem detalhe do Git")
    return re.sub(r"://[^/\s@]+@", "://", line)[:200]  # o endereço remoto pode levar credencial


def _receive(git):
    """Traz o que outras máquinas enviaram; devolve o motivo quando não deu. O Git recusa se fosse trocar arquivo aberto."""
    if git("rev-parse", "--verify", "--quiet", "@{upstream}").returncode:
        return ""
    if (fetched := git("fetch", "-q")).returncode:
        return "sem acesso ao repositório do Docs (%s)" % _reason(fetched)
    if git("rev-list", "--count", "HEAD..@{upstream}").stdout.strip() in ("", "0"):
        return ""
    busy = git("rev-parse", "--verify", "--quiet", "MERGE_HEAD").returncode == 0
    if busy or (merged := git("merge", "-q", "--no-edit", "@{upstream}")).returncode:
        if not busy and git("rev-parse", "--verify", "--quiet", "MERGE_HEAD").returncode == 0:
            git("merge", "--abort")
        return "há mudanças do Docs para juntar antes" + ("" if busy else " (%s)" % _reason(merged))
    return ""


def _index(git, root, page):
    """README da pasta do arquivo, quando o que falta nele para o commit são só marcas de arquivos dos cards."""
    index = (Path(page).parent / yabook_docs.INDEX).as_posix()
    if page.lower().endswith(".md") or not (root / index).is_file():
        return []
    lines = lambda text: Counter(filter(None, map(str.strip, text.splitlines())))
    now, old = lines((root / index).read_text(encoding="utf-8", errors="replace")), lines(git("show", "HEAD:" + index).stdout)
    ours = all(doc_links.ENTRY.match(line) or line == doc_links.FILES or not old and line.startswith("# ") for line in now - old)
    return [index] if now - old and not old - now and ours else []


def _send(root, pages, card):
    """Commit só destas páginas e push; devolve o motivo quando não deu. O arquivo fica no Docs desta máquina."""
    git = _git(root)
    pages = list(dict.fromkeys([*pages, *(index for page in pages for index in _index(git, root, page))]))
    if git("symbolic-ref", "-q", "HEAD").returncode:
        return "o Docs não está em uma branch"
    if (added := git("add", "--", *pages)).returncode:
        return "o commit do Docs falhou (%s)" % _reason(added)
    if git("diff", "--cached", "--quiet", "HEAD", "--", *pages).returncode:
        saved = git("commit", "-q", "-m", "docs: guardar arquivo do card %s" % card, "--only", "--", *pages)
        if saved.returncode:
            return "o commit do Docs falhou (%s)" % _reason(saved)
    if not git("remote").stdout.strip():
        return "o Docs desta máquina não tem repositório remoto"
    follows = git("rev-parse", "--verify", "--quiet", "@{upstream}").returncode == 0
    push = ("push", "-q") if follows else ("push", "-q", "-u", "origin", "HEAD")
    if not (sent := git(*push)).returncode:
        return ""
    return _receive(git) or ("" if not (sent := git(*push)).returncode else "o envio falhou (%s)" % _reason(sent))


def _sent(root):
    """Páginas que estão no repositório remoto sem commit só desta máquina; None quando o Docs não tem um."""
    git = _git(root)
    for version in ("@{upstream}", "origin/HEAD"):  # a branch pode ainda não acompanhar o remoto
        if not git("rev-parse", "--symbolic-full-name", version).stdout.startswith("refs/remotes/"):
            continue  # a branch pode acompanhar outra desta máquina
        listed, ours = git("ls-tree", "-r", "-z", "--name-only", version), git("diff", "--name-only", "--no-renames", "-z", version + "...HEAD")
        if not listed.returncode and not ours.returncode:
            return set(listed.stdout.split("\0")) - set(ours.stdout.split("\0"))
    return set() if git("remote").stdout.strip() else None


def _heading(text, section):
    """(posição entre os títulos, título) da seção; a tela rola até ela."""
    front = doc_links.FRONT.match(text).end()  # a tela mostra os metadados do topo à parte, sem títulos
    found = [item for item in yabook_docs.headings(text) if not 0 < item[0] < front]
    for position, (start, anchor) in enumerate(found):
        if anchor == section:
            return position, re.sub(r"^\ufeff?#+\s*|\s*#*\s*$|[`*]", "", text[start:].split("\n", 1)[0])
    return None, section


def _documents(data, root):
    docs = doc_links._open(root)
    sent, result = _sent(docs.root), []
    for item in doc_links.of_card(data, docs.root, docs):
        page = item["pagina"]
        entry = {key: item[key] for key in ("pagina", "secao", "aviso") if key in item}
        entry.update(nome=Path(page).name, disponivel=page in docs.files)
        if entry["disponivel"]:
            entry["tamanho"] = (docs.root / page).stat().st_size
            entry["enviado"] = sent is None or page in sent
        if item.get("secao"):
            entry["posicao"], entry["titulo_secao"] = _heading(docs.pages.get(page, ""), item["secao"])
        result.append(entry)
    return result


def shown(store, cfg, data, index):
    """O que a aba mostra: documentos ligados, pastas do Docs e a pasta do assunto do card. Falha no Docs não fecha o card."""
    links, root = data.get(doc_links.FIELD, []), root_of(cfg)
    absent = [dict(item, nome=Path(item["pagina"]).name, disponivel=False) for item in links]
    if root is None:
        return dict(ligado=False, documentos=absent)
    folders, names = _folders(root), {item["id"]: item["nome"] for item in subjects.listing(store)}
    result = dict(ligado=True, pastas=folders, pasta=doc_transfer.folder_of(data, index, names, folders))
    try:
        return dict(result, documentos=_documents(data, root) if links else [])
    except (OSError, ValueError) as error:
        return dict(result, documentos=absent, aviso="Não foi possível ler o Docs: %s" % error)


def _linked(store, cfg, card, page):
    """Docs aberto, só para página ligada a este card."""
    root = root_of(cfg)
    if root is None:
        raise ValueError("O Docs não está nesta máquina")
    docs = doc_links._open(root)
    if page not in {docs.follow(item["pagina"]) for item in store.get(card)["data"].get(doc_links.FIELD, [])}:
        raise KeyError("Este documento não está ligado ao card")
    if page not in docs.files:
        raise KeyError("O documento não está nesta cópia do Docs")
    return docs


def read(store, cfg, card, page):
    return Path(page).name, (_linked(store, cfg, card, page).root / page).read_bytes()


def add(store, cfg, card, name, content, folder=None, confirmed=False):
    """Guarda o arquivo na pasta do assunto, liga ao card e envia. Suspeita de senha volta para a pessoa decidir."""
    root = root_of(cfg)
    if root is None:
        raise ValueError("O Docs não está nesta máquina")
    name = materials._name(name)
    raw = materials._content(store, name, False, content)
    if reason := doc_transfer.broken(name, raw):
        raise ValueError("O arquivo não abre: " + reason)
    doubt, sure = doc_transfer.secret(name, raw, store.terms)
    if sure:
        raise ValueError("O arquivo %s, e o histórico do Docs guardaria isso. Retire e escolha de novo" % doubt)
    picture = Path(name).suffix.lower() in doc_transfer.IMAGES  # a pessoa vê a imagem que escolheu
    if doubt and not confirmed and not (picture and doubt == doc_transfer.UNREAD):
        return dict(confirmar="%s: %s. O histórico do Docs guarda o que for enviado." % (name, doubt))
    root = Path(yabook_docs.git(root, "rev-parse", "--show-toplevel").strip())
    with docs_lock(root, LOCK_WAIT):
        return _add(store, cfg, card, name, raw, folder, root)


def _add(store, cfg, card, name, raw, folder, root):
    late = _receive(_git(root))  # antes de gravar, para não mexer numa página antiga; sem rede, segue
    with store.lock():
        docs, data = doc_links._open(root), store.get(card)["data"]
        folders, names = _folders(root), {item["id"]: item["nome"] for item in subjects.listing(store)}
        folder = folder or doc_transfer.folder_of(data, tree.index_of(store.list()), names, folders)
        if folder not in folders:
            raise ValueError("Escolha a pasta do Docs onde guardar o arquivo")
        if not data.get("numero"):
            raise ValueError("O card ainda não tem número; rode task numerar")
        item = dict(nome=name, id=hashlib.sha256(raw).hexdigest(), alterado_em=datetime.now().isoformat())
        target = doc_transfer._destination(data, item, folder, {page.casefold() for page in docs.files})
        if yabook_docs.git(root, "check-ignore", "--", target, check=False).strip():
            raise ValueError("O .gitignore do Docs deixa %s fora do envio" % target)
        if (root / target).exists():
            raise ValueError("Este arquivo já está no Docs, em " + target)
        before = dict(docs.pages)
        open_pages = (docs.files - docs.committed) | set(yabook_docs.git(root, "diff", "--name-only", "-z", "HEAD", check=False).split("\0"))
        notice = doc_transfer.place(Tasks(store, cfg, origem="quadro"), docs, data["id"], name, target, raw)
        # Página que outro chat já estava mudando fica fora deste commit: a marca do card segue no commit dele.
        pages = [target, *(page for page, text in docs.pages.items() if page != target and before.get(page) != text and page not in open_pages)]
    failure = _send(root, pages, "@%s" % data["numero"])
    result = dict(documento=target, enviado=not failure)
    if failure:
        notice = "Guardado no Docs desta máquina, mas ainda não enviado: %s." % (late or failure)
    return dict(result, aviso=notice) if notice else result


def handle(store, cfg, body):
    if not isinstance(body, dict):
        raise ValueError("Pedido inválido")
    action, card = body.get("acao"), body["tarefa"]
    if action == "adicionar":
        return add(store, cfg, card, body.get("nome"), body.get("base64"), body.get("pasta"), body.get("conferido") is True)
    if action == "enviar":
        docs = _linked(store, cfg, card, body["pagina"])
        with docs_lock(docs.root, LOCK_WAIT):
            failure = _send(docs.root, [body["pagina"]], doc_links._name(store.get(card)["data"]))
        if failure:
            raise ValueError("Ainda não enviado: %s. O arquivo continua no Docs desta máquina." % failure)
        return dict(enviado=True)
    if action == "receber":
        root = root_of(cfg)
        if root is None:
            failure = "o Docs não está nesta máquina"
        elif _git(root)("rev-parse", "--verify", "--quiet", "@{upstream}").returncode:
            failure = "a branch do Docs não acompanha um repositório remoto"
        else:
            with docs_lock(root, LOCK_WAIT):
                failure = _receive(_git(root))
        if failure:
            raise ValueError("Não foi possível atualizar o Docs: %s." % failure)
        return dict(recebido=True)
    raise ValueError("Ação de documento inválida")
